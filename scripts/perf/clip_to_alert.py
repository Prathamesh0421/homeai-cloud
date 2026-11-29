#!/usr/bin/env python3
"""Clip -> alert stage timings for S-7 (docs/05 §7, docs/08 §4).

Uploads ``--clips`` clips at ``--rate`` per second through the gateway and times each stage:

- upload -> queued        send to ingest response (script clock)
- queued -> analyzed      ingest response to the detection's ``detected_at`` (script to server clock)
- analyzed -> decision    ``detected_at`` to the alert's ``triggered_at`` (alert clips only)
- decision -> email sent  ``triggered_at`` to the first email ``sent_at`` (alert clips only)
- clip -> handoff         send to C3's ``handoff ok`` log line (``--compose-project``), else the
                          first poll that sees the clip analyzed (about 2 s resolution)

Clips are tracked with one list call about every 2 s (C3 allows 60 record reads a minute).
``--alert-clips N`` makes N of the clips raise a real alert (and notify); they are resolved
afterwards. ``--warmup N`` first sends N clips and waits for them, so a cold stack does not set
the p95; they are in no number and not in the CSV.

``--stop-container NAME`` stops one worker (``--kill`` crashes it) at the first moment from
``--stop-at`` seconds when the deployment panel shows 2 clips in processing, and reports which
clips it held and which were retried. A clip held by a killed worker is reclaimed by another only
after the 120 s visibility timeout, so use ``--timeout 240``.

    python scripts/perf/clip_to_alert.py --clips 100 --rate 2 --workers 1 \\
        --compose-project c3s7a --csv results/clip_to_alert_1worker.csv

Secrets come from the environment (DEMO_PASSWORD, SERVICE_CLIENT_SECRET_DEVICE); the dev
defaults only work on a local stack.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlparse

import httpx

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "integration"))
sys.path.insert(0, str(ROOT / "scripts"))

import seed_ids  # noqa: E402
from stack import Stack, StackError  # noqa: E402

OPS = "ops@homeai.test"  # records of every house
OWNER = "owner.maple@acme.test"  # reads and resolves Maple's alerts
LOCAL_HOSTS = {"localhost", "127.0.0.1"}
PAGE_SIZE = 100
POLL_S = 2.0
SECONDS_PER_READ = 1.2  # stays under C3's 60 reads a minute
OFFSET_WARN_S = 0.5
D2_TARGET_MS = 5000
STOP_WHEN_PROCESSING = 2
STOP_POLL_S = 0.05
STAGES = (
    ("upload → queued", "upload_to_queued_ms"),
    ("queued → analyzed", "queued_to_analyzed_ms"),
    ("analyzed → decision", "analyzed_to_decision_ms"),
    ("decision → email sent", "decision_to_email_ms"),
)
TIME_COLUMNS = (
    "sent_at",
    "response_at",
    "uploaded_at",
    "detected_at",
    "handoff_at",
    "triggered_at",
    "email_sent_at",
)
STAGE_COLUMNS = (
    "upload_to_queued_ms",
    "queued_to_analyzed_ms",
    "analyzed_to_decision_ms",
    "decision_to_email_ms",
    "clip_to_handoff_ms",
    "server_upload_to_detected_ms",
)
CSV_COLUMNS = [
    *("media_id", "clip", "alert_clip", "status", "handoff_status", "attempts", "handoff_worker"),
    *TIME_COLUMNS[:5],
    *("handoff_source", "alert_id"),
    *TIME_COLUMNS[5:],
    *STAGE_COLUMNS,
    "error",
]


@dataclass
class Clip:
    """One uploaded clip. Times are epoch seconds."""

    clip: str
    alert_clip: bool = False
    media_id: str | None = None
    status: str = "not_uploaded"
    handoff_status: str | None = None
    attempts: int | None = None  # claims made by workers; above 1 means it was retried
    handoff_worker: str | None = None  # container whose log shows the handoff
    detection_id: str | None = None
    sent_at: float | None = None
    response_at: float | None = None
    uploaded_at: float | None = None
    observed_at: float | None = None  # first poll that saw it analyzed
    detected_at: float | None = None
    handoff_at: float | None = None
    handoff_source: str | None = None
    alert_id: str | None = None
    triggered_at: float | None = None
    email_sent_at: float | None = None
    error: str | None = None

    @property
    def finished(self) -> bool:
        return self.status in ("analyzed", "failed", "upload_failed")

    @property
    def ok(self) -> bool:
        return self.status == "analyzed" and self.handoff_status == "done"


def percentile(values: list[float], q: float) -> float:
    """Nearest-rank percentile, as in api_load.py."""
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[max(0, math.ceil(q / 100 * len(ordered)) - 1)]


def parse_time(value: str | None) -> float | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return (parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)).timestamp()


def iso(epoch: float | None) -> str:
    if epoch is None:
        return ""
    return datetime.fromtimestamp(epoch, UTC).isoformat(timespec="milliseconds")


def ms(start: float | None, end: float | None) -> float | None:
    return None if start is None or end is None else (end - start) * 1000


def stage_values(c: Clip) -> dict[str, float | None]:
    return {
        "upload_to_queued_ms": ms(c.sent_at, c.response_at),
        "queued_to_analyzed_ms": ms(c.response_at, c.detected_at),
        "analyzed_to_decision_ms": ms(c.detected_at, c.triggered_at),
        "decision_to_email_ms": ms(c.triggered_at, c.email_sent_at),
        "clip_to_handoff_ms": ms(c.sent_at, c.handoff_at) if c.ok else None,
        "server_upload_to_detected_ms": ms(c.uploaded_at, c.detected_at),
    }


def is_local(base_url: str) -> bool:
    return urlparse(base_url).hostname in LOCAL_HOSTS


# --- clocks ---------------------------------------------------------------------------------


def clock_offset(
    fetch_date: Callable[[], str | None],
    clock: Callable[[], float] = time.time,
    sleep: Callable[[float], None] = time.sleep,
) -> float | None:
    """Server minus script clock, from the moment the ``Date`` header (whole seconds) ticks."""
    previous = None
    for _ in range(60):
        before = clock()
        header = fetch_date()
        after = clock()
        if not header:
            return None
        second = parsedate_to_datetime(header).timestamp()
        if previous is not None and second > previous[0]:
            # The server passed ``second`` between the previous request and this one.
            return second - (previous[1] + after) / 2
        previous = (second, before)
        sleep(0.05)
    return None


# --- uploading ------------------------------------------------------------------------------


def run_schedule(
    count: int,
    rate: float,
    submit: Callable[[int], None],
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """Clip n is due at start + n / rate, so one late clip does not push the later ones back."""
    start = clock()
    for n in range(count):
        wait = start + n / rate - clock()
        if wait > 0:
            sleep(wait)
        submit(n)


def alert_positions(count: int, alerts: int) -> set[int]:
    """Spread ``alerts`` alert clips evenly over ``count`` clips."""
    return {int((i + 0.5) * count / alerts) for i in range(alerts)} if alerts else set()


def upload(stack, feed: str, c: Clip, clock: Callable[[], float] = time.time) -> None:
    c.sent_at = clock()
    try:
        media_id = stack.upload_clip(feed, c.clip)
    except Exception as exc:  # recorded per clip; the run carries on
        c.status, c.error = "upload_failed", f"{type(exc).__name__}: {exc}"[:300]
        return
    c.response_at = clock()
    c.media_id, c.status = media_id, "queued"


# --- reading --------------------------------------------------------------------------------


@dataclass
class Reader:
    """Record reads that wait out 429s (counted, never treated as a clip failure)."""

    stack: object
    token: str
    clock: Callable[[], float] = time.time
    sleep: Callable[[float], None] = time.sleep
    requests: int = 0
    rate_limited: int = 0

    def get(self, path: str, token: str | None = None, **params) -> dict:
        while True:
            r = self.stack.request("GET", path, token or self.token, params=params)
            self.requests += 1
            if r.status_code != 429:
                if r.status_code >= 400:
                    raise StackError(f"GET {path} -> {r.status_code}: {r.text[:300]}")
                return r.json()
            self.rate_limited += 1
            self.sleep(float(r.headers.get("Retry-After", 5)))

    def records(self, entity: str, wanted: set[str], key: str, **params) -> dict[str, dict]:
        """Rows of ``entity`` whose ``key`` is in ``wanted``, newest first, until all are found."""
        found: dict[str, dict] = {}
        page = 1
        while True:
            body = self.get(f"/api/v1/records/{entity}", page=page, page_size=PAGE_SIZE, **params)
            for row in body["data"]:
                if row.get(key) in wanted:
                    found[row[key]] = row
            if len(found) >= len(wanted) or page * PAGE_SIZE >= body["meta"]["total"]:
                return found
            page += 1


def poll_clips(reader: Reader, clips: list[Clip], since: str) -> None:
    pending = {c.media_id: c for c in clips if c.media_id and not c.finished}
    if not pending:
        return
    rows = reader.records("clips", set(pending), "id", **{"from": since})
    seen = reader.clock()
    for media_id, row in rows.items():
        c = pending[media_id]
        c.status = row["status"]
        c.uploaded_at = parse_time(row.get("uploaded_at"))
        c.handoff_status = row.get("handoff_status")
        c.detection_id = row.get("detection_id")
        c.attempts = row.get("attempts")
        c.error = row.get("error") if c.status == "failed" else None
        if c.status == "analyzed":
            c.observed_at = seen


def track(
    reader: Reader,
    clips: list[Clip],
    since: str,
    uploads_done: Callable[[], bool],
    timeout: float,
    on_poll: Callable[[], None] = lambda: None,
) -> bool:
    """Poll until every clip has finished; False if ``timeout`` after the last upload passed."""
    deadline = None
    while True:
        before = reader.requests
        poll_clips(reader, clips, since)
        on_poll()
        if uploads_done():
            if all(c.finished for c in clips):
                return True
            deadline = deadline or reader.clock() + timeout
            if reader.clock() >= deadline:
                return False
        reader.sleep(max(POLL_S, (reader.requests - before) * SECONDS_PER_READ))


# --- stopping a worker ----------------------------------------------------------------------


@dataclass
class WorkerStop:
    """One worker stopped during the upload phase, and what happened."""

    container: str
    at: float  # earliest time, in seconds after the uploads start
    kill: bool = False
    processing: int | None = None  # clips the panel showed in processing just before
    started_at: float | None = None
    returned_at: float | None = None
    held: list[str] = field(default_factory=list)  # still claimed by it after the command
    error: str | None = None

    @property
    def command(self) -> list[str]:
        if self.kill:
            return ["docker", "kill", self.container]
        return ["docker", "stop", "-t", "10", self.container]


def stop_worker(
    stop: WorkerStop,
    reader: Reader,
    upload_s: float,
    since: str,
    command: Callable[[list[str]], tuple[int, str]],
) -> None:
    """Wait for ``stop.at``, then for 2 clips in processing, and stop the container once.
    Problems go in ``stop.error``; the run carries on."""
    clock, sleep = reader.clock, reader.sleep
    start = clock()
    try:
        code, out = command(
            ["docker", "inspect", "--format", "{{.Config.Hostname}}", stop.container]
        )
        if code:
            stop.error = f"docker inspect failed: {out.strip()[:200]}"
            return
        hostname = out.strip()
        sleep(max(0.0, start + stop.at - clock()))
        highest = 0
        while True:
            panel = reader.get("/api/v1/models/deployment")["data"]
            processing = panel["queue"]["processing"]
            highest = max(highest, processing)
            if processing >= STOP_WHEN_PROCESSING:
                break
            if clock() >= start + upload_s:
                stop.error = (
                    f"processing never reached {STOP_WHEN_PROCESSING} while clips were being "
                    f"uploaded (highest seen {highest}); the worker was not stopped"
                )
                return
            sleep(STOP_POLL_S)
        stop.processing = processing
        stop.started_at = clock()
        code, out = command(stop.command)
        stop.returned_at = clock()
        if code:
            stop.error = f"{' '.join(stop.command)} failed: {out.strip()[:200]}"
            return
        rows = reader.get(
            "/api/v1/records/clips",
            page=1,
            page_size=PAGE_SIZE,
            status="processing",
            **{"from": since},
        )["data"]
        # A worker id is "<container hostname>-<pid>".
        stop.held = [
            row["id"] for row in rows if str(row.get("worker_id")).startswith(f"{hostname}-")
        ]
    except Exception as exc:  # reported with the results
        stop.error = f"{type(exc).__name__}: {exc}"[:300]


def stop_report(stop: WorkerStop, clips: list[Clip]) -> list[str]:
    if stop.error:
        return ["", f"worker stop: FAILED: {stop.error}"]
    first = min(c.sent_at for c in clips if c.sent_at is not None)
    retried = [c for c in clips if (c.attempts or 0) > 1]
    others = [c for c in clips if (c.attempts or 0) <= 1]

    def longest(group: list[Clip]) -> str:
        xs = [v for c in group if (v := stage_values(c)["clip_to_handoff_ms"]) is not None]
        return f"{max(xs):.0f} ms (n={len(xs)})" if xs else "none"

    out = [
        "",
        f"worker stop: {' '.join(stop.command)} at +{stop.started_at - first:.1f} s after the first "
        f"upload (processing={stop.processing} on the deployment panel); "
        f"returned after {stop.returned_at - stop.started_at:.1f} s",
        f"  still claimed by that worker after the command: {len(stop.held)} clip(s) "
        + " ".join(stop.held),
        f"  retried clips (attempts > 1): {len(retried)}",
    ]
    for c in retried:
        total = stage_values(c)["clip_to_handoff_ms"]
        out.append(
            f"    {c.media_id}: attempts={c.attempts} status={c.status} "
            + ("no handoff" if total is None else f"clip → handoff {total:.0f} ms")
            + f" handed off by {c.handoff_worker or 'unknown'}"
        )
    out.append(f"  longest clip → handoff: retried {longest(retried)}, others {longest(others)}")
    done = [c.handoff_at for c in clips if c.ok and c.handoff_at is not None]
    if done:
        out.append(f"  last handoff {max(done) - stop.started_at:.1f} s after the stop")
    if stop.kill:
        out.append(
            "  a clip a killed worker was processing waits for the 120 s visibility timeout "
            "before another worker reclaims it."
        )
    return out


# --- after the run --------------------------------------------------------------------------


def run_command(cmd: list[str]) -> tuple[int, str]:
    proc = subprocess.run(cmd, capture_output=True, text=True)
    return proc.returncode, proc.stdout + proc.stderr


def handoff_log_times(
    project: str,
    since: str,
    run: Callable[[list[str]], tuple[int, str]] = run_command,
    owners: dict[str, str] | None = None,
) -> dict[str, float]:
    """``detection_id -> time`` of the first ``handoff ok`` line in the c3-worker logs, using
    Docker's own timestamps. The line carries no media id; clips are matched by detection id.
    ``owners``, if given, is filled with the container that logged each of those lines."""
    filters = (f"project={project}", "service=c3-worker")
    ps = ["docker", "ps", "-a", "--format", "{{.Names}}"]
    for value in filters:
        ps += ["--filter", f"label=com.docker.compose.{value}"]
    code, out = run(ps)
    times: dict[str, float] = {}
    for name in out.split() if code == 0 else []:
        code, logs = run(["docker", "logs", "--timestamps", "--since", since, name])
        for line in logs.splitlines() if code == 0 else []:
            stamp, _, payload = line.partition(" ")
            try:
                entry = json.loads(payload)
                if entry.get("msg") != "handoff ok":
                    continue
                detection_id = entry["extra"]["detection_id"]
                # Docker prints nanoseconds; datetime takes microseconds.
                head, _, fraction = stamp.rstrip("Z").partition(".")
                at = parse_time(f"{head}.{(fraction + '000000')[:6]}+00:00")
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
            if detection_id not in times or at < times[detection_id]:
                times[detection_id] = at
                if owners is not None:
                    owners[detection_id] = name
    return times


def apply_handoff(
    clips: list[Clip], log_times: dict[str, float], owners: dict[str, str] | None = None
) -> None:
    for c in clips:
        if not c.ok:
            continue
        c.handoff_worker = (owners or {}).get(c.detection_id)
        if c.detection_id in log_times:
            c.handoff_at, c.handoff_source = log_times[c.detection_id], "worker log"
        else:
            c.handoff_at, c.handoff_source = c.observed_at, "polling"


def add_detections(reader: Reader, clips: list[Clip], since: str) -> None:
    wanted = {c.media_id: c for c in clips if c.status == "analyzed"}
    if wanted:
        rows = reader.records("detections", set(wanted), "media_id", **{"from": since})
        for media_id, row in rows.items():
            wanted[media_id].detected_at = parse_time(row.get("detected_at"))


def add_alerts(reader: Reader, owner_token: str, clips: list[Clip], since: str) -> None:
    wanted = {c.media_id: c for c in clips if c.alert_clip and c.media_id}
    if not wanted:
        return
    rows = reader.records("alerts", set(wanted), "media_id", **{"from": since})
    for media_id, row in rows.items():
        c = wanted[media_id]
        c.alert_id = row.get("id") or row.get("alert_id")
        c.triggered_at = parse_time(row.get("triggered_at"))
        detail = reader.get(f"/api/v1/alerts/{c.alert_id}", owner_token)["data"]
        sent = [
            parse_time(n["sent_at"])
            for n in detail["notifications"]
            if n["channel"] == "email" and n.get("sent_at")
        ]
        c.email_sent_at = min(sent, default=None)


def resolve_alerts(reader: Reader, owner_token: str, clips: list[Clip]) -> tuple[int, list[str]]:
    """Resolve every alert this run raised. Returns (resolved, problems)."""
    resolved, problems = 0, []
    for c in clips:
        if not c.alert_id:
            continue
        for action in ("acknowledge", "resolve"):
            r = reader.stack.request(
                "POST", f"/api/v1/alerts/{c.alert_id}/{action}", owner_token, json={}
            )
        if r.status_code < 400:
            resolved += 1
        else:
            problems.append(f"{c.alert_id}: {r.status_code} {r.text[:150]}")
    return resolved, problems


# --- output ---------------------------------------------------------------------------------


def report(args, clips: list[Clip], offset: float | None, reader: Reader, in_time: bool) -> str:
    values = [stage_values(c) for c in clips]

    def column(key: str) -> list[float]:
        return [v[key] for v in values if v[key] is not None]

    def line(label: str, key: str) -> str:
        xs = column(key)
        if not xs:
            return f"{label:<32} n=0   not measured"
        return (
            f"{label:<32} n={len(xs):<4} p50={percentile(xs, 50):8.0f}  "
            f"p95={percentile(xs, 95):8.0f}  max={max(xs):8.0f}  ms"
        )

    sources = [c.handoff_source for c in clips if c.handoff_source]
    from_log = sources.count("worker log")
    source = f"{from_log} from the worker log, {len(sources) - from_log} from polling (about 2 s resolution)"
    failed = sum(c.status in ("failed", "upload_failed") for c in clips)
    unfinished = sum(not c.finished for c in clips)
    pending = sum(c.status == "analyzed" and c.handoff_status != "done" for c in clips)
    alerts = sum(c.alert_clip for c in clips)
    out = [
        f"clip_to_alert: {args.clips} clips at {args.rate:g}/s, clip {args.clip}, "
        f"{alerts} alert clips, workers={args.workers}, {args.base_url}",
        "clock offset (server - script): "
        + ("not measured" if offset is None else f"{offset:+.3f} s"),
    ]
    if offset is not None and abs(offset) > OFFSET_WARN_S:
        out.append(
            f"WARNING: clock offset above {OFFSET_WARN_S} s; cross-clock stages are unreliable"
        )
    out += ["", *(line(label, key) for label, key in STAGES), ""]
    out += [
        line("clip → handoff (total)", "clip_to_handoff_ms"),
        f"  handoff times: {source}",
        line("cross-check: upload → detected", "server_upload_to_detected_ms"),
        "  (server clock only; detected_at is set just before the C2 call, so it slightly "
        "underestimates handoff)",
        "",
        "queued → analyzed and clip → handoff compare the script clock with the server clock.",
        "analyzed → decision and decision → email have data for alert clips only.",
    ]
    if args.warmup:
        out.append(
            f"warm-up: {args.warmup} clips of {args.clip} were sent and finished first; "
            "they are not in any number here or in the CSV."
        )
    if is_local(args.base_url):
        out.append(
            "email sent = C2 sent_at with the log notifier (NOTIFIER=log): a log write, not an email."
        )
    out += [
        "",
        f"sent={len(clips)} finished_ok={sum(c.ok for c in clips)} failed={failed} "
        f"handoff_not_done={pending} unfinished={unfinished} "
        f"({'all finished' if in_time else f'timed out after {args.timeout:g} s'})",
        f"record reads={reader.requests} 429 responses={reader.rate_limited}",
        f"retried clips (attempts > 1): {sum((c.attempts or 0) > 1 for c in clips)}",
    ]
    totals = column("clip_to_handoff_ms")
    if totals:
        p95 = percentile(totals, 95)
        passed = p95 < D2_TARGET_MS and not (failed or unfinished or pending)
        missing = failed + unfinished + pending
        out.append(
            f"D2 target (clip → handoff p95 < {D2_TARGET_MS} ms at 1 clip/s): "
            f"{'PASS' if passed else 'FAIL'}, p95={p95:.0f} ms at {args.rate:g}/s"
            + (f", {missing} clips without a handoff" if missing else "")
            + ("" if args.rate == 1 else " (not the target's rate)")
        )
    else:
        out.append("D2 target: FAIL, no clip reached handoff")
    out += ["", "| Stage | Workers | p50 (ms) | p95 (ms) | Notes |", "|---|---|---|---|---|"]
    for label, key in STAGES:
        xs = column(key)
        cells = (
            f"{percentile(xs, 50):.0f} | {percentile(xs, 95):.0f} | n={len(xs)}"
            if xs
            else "— | — | not measured"
        )
        out.append(f"| {label} | {args.workers} | {cells} |")
    return "\n".join(out)


def write_csv(path: Path, clips: list[Clip]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as fh:
        writer = csv.DictWriter(fh, CSV_COLUMNS)
        writer.writeheader()
        for c in clips:
            row = {k: getattr(c, k, None) for k in CSV_COLUMNS}
            row.update({k: iso(getattr(c, k)) for k in TIME_COLUMNS})
            row.update({k: "" if v is None else f"{v:.0f}" for k, v in stage_values(c).items()})
            writer.writerow(row)


# --- run ------------------------------------------------------------------------------------


def _rate(text: str) -> float:
    value = float(text.removesuffix("/s"))
    if value <= 0:
        raise argparse.ArgumentTypeError("must be above 0")
    return value


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--base-url", default=os.environ.get("HOMEAI_API_URL", "http://localhost:8080"))
    p.add_argument("--clips", type=int, default=100)
    p.add_argument("--rate", type=_rate, default=2.0, help="clips per second")
    p.add_argument("--clip", default="cough.wav", help="demo clip that raises no alert")
    p.add_argument("--alert-clip", default="glass_break.wav", help="demo clip that raises one")
    p.add_argument("--feed", default="maple_kitchen_mic", choices=sorted(seed_ids.FEEDS))
    p.add_argument("--workers", default="1", help="label for the Workers column")
    p.add_argument("--timeout", type=float, default=180, help="seconds after the last upload")
    p.add_argument("--csv", type=Path, help="write one row per clip here")
    p.add_argument("--alert-clips", type=int, default=0, help="how many clips raise an alert")
    p.add_argument(
        "--allow-alerts", action="store_true", help="allow alert clips on a non-local stack"
    )
    p.add_argument("--compose-project", help="read handoff times from this project's worker logs")
    p.add_argument("--warmup", type=int, default=0, help="unmeasured clips sent before the run")
    p.add_argument("--stop-container", help="c3-worker container to stop during the uploads")
    p.add_argument(
        "--stop-at", type=float, help="earliest stop, seconds after uploads start (default 20)"
    )
    p.add_argument("--kill", action="store_true", help="docker kill instead of docker stop")
    args = p.parse_args(argv)
    if args.clips < 1 or not 0 <= args.alert_clips <= args.clips:
        p.error("--clips must be >= 1 and --alert-clips between 0 and --clips")
    if args.warmup < 0:
        p.error("--warmup must be 0 or more")
    if not args.stop_container and (args.kill or args.stop_at is not None):
        p.error("--kill and --stop-at need --stop-container")
    if args.stop_container and not is_local(args.base_url):
        p.error("--stop-container drives the local Docker stack: use a localhost URL")
    args.stop_at = 20.0 if args.stop_at is None else args.stop_at
    if args.stop_container and not 0 <= args.stop_at < args.clips / args.rate:
        p.error("--stop-at must fall inside the upload phase (clips / rate seconds)")
    if args.alert_clips and not is_local(args.base_url) and not args.allow_alerts:
        p.error("alert clips raise real alerts and notify: non-local URL needs --allow-alerts")
    if args.alert_clips and seed_ids.FEEDS[args.feed][1] != "maple":
        p.error("alert clips need a Maple feed (its owner resolves the alerts)")
    return args


def default_stack_factory(base_url: str) -> Callable[[], Stack]:
    tokens: dict[str, str] = {}  # shared, so each thread's client logs in only once
    password = os.environ.get("DEMO_PASSWORD", "Demo!2026")
    return lambda: Stack(base_url, password, timeout=30.0, _tokens=tokens)


def send_and_track(
    args: argparse.Namespace,
    clips: list[Clip],
    stack_factory: Callable[[], object],
    reader: Reader,
    since: str,
    clock: Callable[[], float],
    sleep: Callable[[float], None],
) -> bool:
    """Upload ``clips`` on the schedule and track them; False if they did not finish in time."""
    local = threading.local()

    def send(c: Clip) -> None:
        if not hasattr(local, "stack"):
            local.stack = stack_factory()
        upload(local.stack, args.feed, c, clock)

    with ThreadPoolExecutor(max_workers=16) as pool:
        futures: list = []
        scheduler = threading.Thread(
            target=run_schedule,
            args=(len(clips), args.rate, lambda n: futures.append(pool.submit(send, clips[n]))),
            kwargs={"sleep": sleep},
            daemon=True,
        )
        scheduler.start()

        def uploads_done() -> bool:
            return not scheduler.is_alive() and all(f.done() for f in futures)

        try:
            return track(reader, clips, since, uploads_done, args.timeout)
        finally:
            scheduler.join()


def run(
    args: argparse.Namespace,
    stack_factory: Callable[[], object],
    clock: Callable[[], float] = time.time,
    sleep: Callable[[float], None] = time.sleep,
    command: Callable[[list[str]], tuple[int, str]] = run_command,
) -> int:
    stack = stack_factory()
    ops = stack.user_token(OPS)
    stack.service_token("device-uploader")
    owner = stack.user_token(OWNER) if args.alert_clips else None
    offset = clock_offset(lambda: stack.request("GET", "/", ops).headers.get("Date"), clock, sleep)
    print(
        "[clip_to_alert] clock offset (server - script): "
        + ("not measured" if offset is None else f"{offset:+.3f} s"),
        flush=True,
    )

    if args.warmup:
        warm = [Clip(args.clip) for _ in range(args.warmup)]
        warm_reader = Reader(stack, ops, clock, sleep)
        warm_since = iso(clock() + (offset or 0) - 60)
        in_time = send_and_track(args, warm, stack_factory, warm_reader, warm_since, clock, sleep)
        done = sum(c.ok for c in warm)
        if not (in_time and done == len(warm)):
            print(
                f"[clip_to_alert] warm-up failed: {done} of {len(warm)} clips reached handoff; "
                "nothing was measured",
                file=sys.stderr,
            )
            return 1
        print(f"[clip_to_alert] warm-up done: {done} clips, not measured", flush=True)

    positions = alert_positions(args.clips, args.alert_clips)
    clips = [
        Clip(args.alert_clip if n in positions else args.clip, n in positions)
        for n in range(args.clips)
    ]
    # A minute of slack: the filter is on server time.
    since = iso(clock() + (offset or 0) - 60)
    log_since = iso(clock() + (offset or 0) - 5)
    reader = Reader(stack, ops, clock, sleep)

    stop = stopper = None
    if args.stop_container:
        stop = WorkerStop(args.stop_container, args.stop_at, args.kill)
        stopper = threading.Thread(
            target=stop_worker,
            args=(
                stop,
                Reader(stack_factory(), ops, clock, sleep),
                args.clips / args.rate,
                since,
                command,
            ),
            daemon=True,
        )
        stopper.start()

    try:
        in_time = send_and_track(args, clips, stack_factory, reader, since, clock, sleep)
        if stopper:
            stopper.join()
        add_detections(reader, clips, since)
        add_alerts(reader, owner, clips, since)
    finally:
        if args.alert_clips:
            add_alerts(reader, owner, [c for c in clips if not c.alert_id], since)
            resolved, problems = resolve_alerts(reader, owner, clips)
            print(f"[clip_to_alert] resolved {resolved} alerts raised by this run")
            for problem in problems:
                print(f"[clip_to_alert] could not resolve {problem}", file=sys.stderr)

    log_times: dict[str, float] = {}
    owners: dict[str, str] = {}
    if args.compose_project:
        log_times = handoff_log_times(args.compose_project, log_since, command, owners)
        if not log_times:
            print("[clip_to_alert] no handoff lines in the worker logs; using polling")
    apply_handoff(clips, log_times, owners)

    print(report(args, clips, offset, reader, in_time))
    if stop:
        print("\n".join(stop_report(stop, clips)))
    if args.csv:
        write_csv(args.csv, clips)
        print(f"\n[clip_to_alert] wrote {args.csv}")
    stopped = stop is None or stop.error is None
    return 0 if in_time and stopped and all(c.ok for c in clips) else 1


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        return run(args, default_stack_factory(args.base_url))
    except (StackError, httpx.HTTPError) as exc:
        print(f"[clip_to_alert] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
