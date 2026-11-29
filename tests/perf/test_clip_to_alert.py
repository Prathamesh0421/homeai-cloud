"""S-7: scripts/perf/clip_to_alert.py with a fake stack (no network). Not collected by CI:

pytest tests/perf
"""

from __future__ import annotations

import csv
import json
import subprocess
import sys
from datetime import UTC, datetime
from email.utils import format_datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "perf" / "clip_to_alert.py"
sys.path.insert(0, str(SCRIPT.parent))

import api_load
import clip_to_alert as c2a


class Response:
    def __init__(self, body=None, status_code=200, headers=None):
        self._body, self.status_code, self.headers = body, status_code, headers or {}
        self.text = json.dumps(body)

    def json(self):
        return self._body


class FakeStack:
    """The gateway as the script sees it: ingest, record lists, alert detail and actions."""

    def __init__(self, *, stuck: int = 0, rate_limit_once: bool = False, processing=(0,)):
        self.processing = list(processing)  # panel answers in turn; the last one repeats
        self.held: list[dict] = []
        self.retried: set[str] = set()
        self.uploads: list[str] = []
        self.requests: list[tuple[str, str]] = []
        self.stuck = stuck  # the last N clips never finish
        self.rate_limit_once = rate_limit_once
        self.total = 0

    def user_token(self, email):
        return email

    def service_token(self, client_id):
        return client_id

    def upload_clip(self, feed, clip):
        self.uploads.append(clip)
        return f"m{len(self.uploads):03d}"

    def _rows(self, entity):
        now = c2a.iso(datetime.now(UTC).timestamp())
        ids = [f"m{n:03d}" for n in range(1, len(self.uploads) + 1)]
        stuck = set(ids[len(ids) - self.stuck :]) if self.stuck else set()
        if entity == "clips":
            return [
                {"id": i, "status": "queued" if i in stuck else "analyzed", "uploaded_at": now,
                 "detection_id": f"d-{i}", "handoff_status": "none" if i in stuck else "done",
                 "attempts": 2 if i in self.retried else 1}
                for i in ids
            ]  # fmt: skip
        if entity == "detections":
            return [{"media_id": i, "detected_at": now} for i in ids if i not in stuck]
        return [
            {"alert_id": f"a-{i}", "media_id": i, "triggered_at": now}
            for i, clip in zip(ids, self.uploads, strict=True)
            if clip == "glass_break.wav"
        ]

    def request(self, method, path, token, params=None, json=None):
        if path == "/":
            return Response(headers={})
        self.requests.append((method, path))
        if method == "POST":
            return Response({})
        if path == "/api/v1/models/deployment":
            n = self.processing.pop(0) if len(self.processing) > 1 else self.processing[0]
            return Response({"data": {"queue": {"processing": n}}})
        if params and params.get("status") == "processing":
            return Response({"data": self.held, "meta": {"total": len(self.held)}})
        if self.rate_limit_once:
            self.rate_limit_once = False
            return Response({}, 429, {"Retry-After": "7"})
        if path.startswith("/api/v1/alerts/"):
            sent = c2a.iso(datetime.now(UTC).timestamp())
            return Response({"data": {"notifications": [{"channel": "email", "sent_at": sent}]}})
        rows = self._rows(path.rsplit("/", 1)[1])
        start = (params["page"] - 1) * params["page_size"]
        return Response(
            {"data": rows[start : start + params["page_size"]], "meta": {"total": len(rows)}}
        )


class Clock:
    def __init__(self, t=1000.0):
        self.t = t
        self.sleeps: list[float] = []

    def __call__(self):
        return self.t

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.t += seconds


def test_percentile_matches_api_load():
    values = [15.0, 20.0, 35.0, 40.0, 50.0]
    assert [c2a.percentile(values, q) for q in (5, 30, 40, 50, 95, 100)] == [
        15, 20, 20, 35, 50, 50,
    ]  # fmt: skip
    for q in (0, 33, 50, 95, 99):
        assert c2a.percentile(values, q) == api_load.percentile(values, q)
    assert c2a.percentile([], 95) == 0.0


def test_clips_are_scheduled_on_fixed_times():
    clock, due = Clock(), []
    c2a.run_schedule(10, 2, lambda n: due.append(clock.t), clock, clock.sleep)
    assert due == [1000.0 + n * 0.5 for n in range(10)]


def test_a_slow_upload_does_not_shift_later_clips():
    clock, due = Clock(), []

    def submit(n):
        due.append(clock.t)
        if n == 1:
            clock.t += 1.2  # clip 1 blocks past the times of clips 2 and 3

    c2a.run_schedule(6, 2, submit, clock, clock.sleep)
    assert due == pytest.approx([1000.0, 1000.5, 1001.7, 1001.7, 1002.0, 1002.5])


def test_stage_maths_with_and_without_an_alert():
    full = c2a.Clip(
        "g.wav", True, "m1", "analyzed", "done", sent_at=100.0, response_at=100.2,
        uploaded_at=100.05, detected_at=101.2, handoff_at=101.5, triggered_at=101.3,
        email_sent_at=101.45,
    )  # fmt: skip
    assert c2a.stage_values(full) == pytest.approx(
        {
            "upload_to_queued_ms": 200,
            "queued_to_analyzed_ms": 1000,
            "analyzed_to_decision_ms": 100,
            "decision_to_email_ms": 150,
            "clip_to_handoff_ms": 1500,
            "server_upload_to_detected_ms": 1150,
        }
    )
    missing = c2a.Clip("c.wav", False, "m2", "analyzed", "done", sent_at=100.0, response_at=100.3)
    values = c2a.stage_values(missing)
    assert values["upload_to_queued_ms"] == pytest.approx(300)
    assert [v for k, v in values.items() if k != "upload_to_queued_ms"] == [None] * 5


def test_a_hundred_clips_need_few_reads_and_a_429_is_waited_out():
    stack, clock = FakeStack(rate_limit_once=True), Clock()
    clips = [c2a.Clip("cough.wav") for _ in range(100)]
    for c in clips:
        c2a.upload(stack, "maple_kitchen_mic", c, clock)
    reader = c2a.Reader(stack, "ops", clock, clock.sleep)
    assert c2a.track(reader, clips, "since", lambda: True, timeout=60) is True
    assert all(c.ok for c in clips)
    assert reader.requests == 2  # the 429 and the retry, for all 100 clips
    assert (reader.rate_limited, clock.sleeps) == (1, [7.0])


def test_more_than_one_page_is_followed():
    stack, clock = FakeStack(), Clock()
    clips = [c2a.Clip("cough.wav") for _ in range(150)]
    for c in clips:
        c2a.upload(stack, "maple_kitchen_mic", c, clock)
    reader = c2a.Reader(stack, "ops", clock, clock.sleep)
    assert c2a.track(reader, clips, "since", lambda: True, timeout=60) is True
    assert reader.requests == 2


def test_handoff_comes_from_worker_logs_else_polling():
    def command(cmd):
        if cmd[1] == "ps":
            assert "label=com.docker.compose.project=proj" in cmd
            return 0, "proj-c3-worker-1\n"
        line = json.dumps({"msg": "handoff ok", "extra": {"detection_id": "d1"}})
        return 0, f"2026-11-29T00:00:02.123456789Z {line}\nnot json\n"

    times = c2a.handoff_log_times("proj", "since", command)
    assert times == {"d1": c2a.parse_time("2026-11-29T00:00:02.123456+00:00")}
    logged = c2a.Clip(
        "c", media_id="m1", status="analyzed", handoff_status="done", detection_id="d1"
    )
    polled = c2a.Clip(
        "c", media_id="m2", status="analyzed", handoff_status="done", detection_id="d2",
        observed_at=50.0,
    )  # fmt: skip
    c2a.apply_handoff([logged, polled], times)
    assert (logged.handoff_source, polled.handoff_source) == ("worker log", "polling")
    assert polled.handoff_at == 50.0
    assert c2a.handoff_log_times("proj", "since", lambda cmd: (1, "no docker")) == {}


def test_clock_offset_from_the_date_header_tick():
    clock = Clock(1000.30)

    def server():
        return format_datetime(datetime.fromtimestamp(int(clock.t + 2.0), UTC))

    assert c2a.clock_offset(server, clock, clock.sleep) == pytest.approx(2.0, abs=0.06)
    assert c2a.clock_offset(lambda: None, clock, clock.sleep) is None


def _run(stack, tmp_path, *argv):
    args = c2a.parse_args(["--rate", "1000", "--csv", str(tmp_path / "out.csv"), *argv])
    clock = Clock()
    return c2a.run(args, lambda: stack, clock, clock.sleep)


def test_a_clip_that_never_finishes_is_reported_and_exits_non_zero(tmp_path, capsys):
    code = _run(FakeStack(stuck=1), tmp_path, "--clips", "4", "--timeout", "10")
    out = capsys.readouterr().out
    assert code == 1
    assert "finished_ok=3 failed=0 handoff_not_done=0 unfinished=1 (timed out after 10 s)" in out
    assert "FAIL" in out and "1 clips without a handoff" in out
    assert "| upload → queued | 1 |" in out
    assert "| analyzed → decision | 1 | — | — | not measured |" in out


def test_alert_run_measures_alert_stages_resolves_alerts_and_writes_csv(tmp_path, capsys):
    stack = FakeStack()
    code = _run(stack, tmp_path, "--clips", "6", "--alert-clips", "2")
    out = capsys.readouterr().out
    assert code == 0, out
    assert stack.uploads.count("glass_break.wav") == 2
    posts = [path for method, path in stack.requests if method == "POST"]
    assert len(posts) == 4 and sum(p.endswith("/resolve") for p in posts) == 2
    assert "resolved 2 alerts" in out
    assert "| decision → email sent | 1 |" in out and "n=2" in out
    rows = list(csv.DictReader((tmp_path / "out.csv").open()))
    assert len(rows) == 6
    assert list(rows[0]) == c2a.CSV_COLUMNS
    assert sum(bool(r["email_sent_at"]) for r in rows) == 2


def test_warmup_clips_are_sent_first_and_left_out_of_the_results(tmp_path, capsys):
    stack = FakeStack()
    code = _run(stack, tmp_path, "--clips", "4", "--warmup", "3")
    out = capsys.readouterr().out
    assert code == 0, out
    assert len(stack.uploads) == 7
    assert "warm-up: 3 clips" in out and "sent=4 finished_ok=4" in out
    assert "| upload → queued | 1 |" in out and "n=4" in out and "n=7" not in out
    rows = list(csv.DictReader((tmp_path / "out.csv").open()))
    assert [r["media_id"] for r in rows] == ["m004", "m005", "m006", "m007"]


def test_a_failed_warmup_stops_before_measuring(tmp_path, capsys):
    stack = FakeStack(stuck=1)
    code = _run(stack, tmp_path, "--clips", "4", "--warmup", "2", "--timeout", "10")
    captured = capsys.readouterr()
    assert code == 1
    assert len(stack.uploads) == 2
    assert "warm-up failed: 1 of 2" in captured.err and "sent=" not in captured.out
    assert not (tmp_path / "out.csv").exists()


def _docker(clock, code=0):
    """A fake docker command runner that notes when each command ran."""
    calls: list[tuple[float, list[str]]] = []

    def command(cmd):
        calls.append((clock.t, cmd))
        if cmd[1] == "inspect":
            return 0, "abc123\n"
        return code, "" if code == 0 else "no such container"

    return command, calls


def _stop(stack, stop, clock, command, upload_s=60):
    reader = c2a.Reader(stack, "ops", clock, clock.sleep)
    c2a.stop_worker(stop, reader, upload_s, "since", command)


def test_worker_is_stopped_once_after_the_time_and_with_two_in_processing():
    stack, clock = FakeStack(processing=(0, 1, 2)), Clock()
    command, calls = _docker(clock)
    stop = c2a.WorkerStop("w2", at=20)
    _stop(stack, stop, clock, command)
    assert [cmd for _, cmd in calls[1:]] == [["docker", "stop", "-t", "10", "w2"]]
    assert calls[1][0] == pytest.approx(1000 + 20 + 2 * c2a.STOP_POLL_S)
    assert (stop.processing, stop.error, stop.held) == (2, None, [])


def test_kill_reports_the_clips_the_worker_still_held():
    stack, clock = FakeStack(processing=(2,)), Clock()
    stack.held = [{"id": "m1", "worker_id": "abc123-1"}, {"id": "m2", "worker_id": "other-1"}]
    command, calls = _docker(clock)
    stop = c2a.WorkerStop("w2", at=0, kill=True)
    _stop(stack, stop, clock, command)
    assert calls[1][1] == ["docker", "kill", "w2"]
    assert stop.held == ["m1"]


def test_worker_is_left_alone_if_two_are_never_in_processing():
    stack, clock = FakeStack(processing=(1,)), Clock()
    command, calls = _docker(clock)
    stop = c2a.WorkerStop("w2", at=1)
    _stop(stack, stop, clock, command, upload_s=2)
    assert len(calls) == 1  # only the inspect
    assert "highest seen 1" in stop.error and "not stopped" in stop.error


def test_a_failing_docker_command_is_reported():
    stack, clock = FakeStack(processing=(2,)), Clock()
    command, _ = _docker(clock, code=1)
    stop = c2a.WorkerStop("w2", at=0)
    _stop(stack, stop, clock, command)
    assert "docker stop -t 10 w2 failed: no such container" in stop.error
    assert "FAILED" in "\n".join(c2a.stop_report(stop, []))


def test_stop_report_separates_retried_clips_from_the_rest():
    def clip(media_id, sent, done, attempts):
        return c2a.Clip(
            "c", media_id=media_id, status="analyzed", handoff_status="done", attempts=attempts,
            sent_at=sent, handoff_at=done, handoff_worker="w1",
        )  # fmt: skip

    clips = [clip("fast", 100.0, 102.0, 1), clip("held", 120.0, 245.0, 2)]
    stop = c2a.WorkerStop("w2", 20, True, 2, started_at=121.0, returned_at=121.2, held=["held"])
    text = "\n".join(c2a.stop_report(stop, clips))
    assert "docker kill w2 at +21.0 s" in text and "processing=2" in text
    assert "held: attempts=2 status=analyzed clip → handoff 125000 ms handed off by w1" in text
    assert "retried 125000 ms (n=1), others 2000 ms (n=1)" in text
    assert "last handoff 124.0 s after the stop" in text and "120 s visibility" in text


@pytest.mark.parametrize(("processing", "expected"), [(2, 0), (0, 1)])
def test_run_with_a_worker_stop(processing, expected, tmp_path, capsys):
    stack = FakeStack(processing=(processing,))
    stack.retried = {"m002"}
    args = c2a.parse_args(
        ["--rate", "1000", "--clips", "4", "--stop-container", "w2", "--stop-at", "0",
         "--csv", str(tmp_path / "out.csv")]
    )  # fmt: skip
    clock = Clock()
    command, _ = _docker(clock)
    assert c2a.run(args, lambda: stack, clock, clock.sleep, command) == expected
    out = capsys.readouterr().out
    assert "retried clips (attempts > 1): 1" in out
    assert ("worker stop: FAILED" in out) is bool(expected)
    assert [r["attempts"] for r in csv.DictReader((tmp_path / "out.csv").open())][1] == "2"


@pytest.mark.parametrize(
    "argv",
    [
        ["--kill"],
        ["--stop-at", "5"],
        ["--stop-container", "w", "--base-url", "http://44.226.166.194"],
        ["--stop-container", "w", "--clips", "10", "--rate", "1", "--stop-at", "30"],
    ],
)
def test_bad_worker_stop_options_are_refused(argv):
    with pytest.raises(SystemExit):
        c2a.parse_args(argv)


@pytest.mark.parametrize("url", ["http://44.226.166.194", "https://homeai.example"])
def test_alert_clips_are_refused_on_a_remote_stack_before_anything_runs(url, monkeypatch):
    monkeypatch.setattr(c2a, "run", lambda *a, **k: pytest.fail("must not run"))
    with pytest.raises(SystemExit) as exc:
        c2a.main(["--base-url", url, "--alert-clips", "1"])
    assert exc.value.code == 2
    allowed = c2a.parse_args(["--base-url", url, "--alert-clips", "1", "--allow-alerts"])
    assert allowed.alert_clips == 1
    assert c2a.parse_args(["--base-url", "http://127.0.0.1:8080", "--alert-clips", "1"])


@pytest.mark.parametrize(
    "command",
    [
        [str(SCRIPT), "--help"],
        ["-c", f"import runpy; runpy.run_path({str(SCRIPT)!r}, run_name='imported')"],
    ],
)
def test_help_and_isolated_import(command):
    proc = subprocess.run([sys.executable, "-I", *command], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
