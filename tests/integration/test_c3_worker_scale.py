"""I-8 (docs/05 §4): two C3 workers share 20 clips; each clip is processed exactly once.

Needs the stack with two workers (``--scale c3-worker=2``) and skips with fewer. Nothing else may
be uploading while it runs. ``cough.wav`` raises no alert and no settings are changed.

One detection per ``media_id`` is enforced by the unique index ``ux_media_id``, so it cannot show
that a clip was processed twice. Two other checks can: every clip was claimed once
(``attempts == 1``), and the two workers' ``processed`` counters rise by exactly 20 together.
The claim itself is one ``find_one_and_update``; the repository tests cover its query and two
claims made one after the other, not concurrent claims.
"""

from __future__ import annotations

import time
from collections import Counter
from datetime import UTC, datetime, timedelta

import pytest

pytestmark = pytest.mark.integration

OPS = "ops@homeai.test"
FEED = "maple_kitchen_mic"
CLIP = "cough.wav"
CLIPS = 20
FRESH_S = 30  # a stopped worker's heartbeat stays in the collection for up to 10 minutes
SETTLE_S = 12  # a little over one heartbeat, so the counters are up to date


def deployment(stack, token) -> dict:
    return stack.call("GET", "/api/v1/models/deployment", token)["data"]


def live_counters(data: dict) -> dict[str, int]:
    """``worker_id -> processed`` for workers with a recent heartbeat."""
    cutoff = datetime.now(UTC) - timedelta(seconds=FRESH_S)
    counters = {}
    for worker in data["workers"]:
        beat = datetime.fromisoformat(worker["last_heartbeat"].replace("Z", "+00:00"))
        if (beat if beat.tzinfo else beat.replace(tzinfo=UTC)) > cutoff:
            counters[worker["worker_id"]] = worker["processed"]
    return counters


def idle(data: dict) -> bool:
    return data["queue"]["queued"] == 0 and data["queue"]["processing"] == 0


def wait_until(check, within: float, what: str, every: float = 2.0):
    deadline = time.monotonic() + within
    while True:
        result = check()
        if result:
            return result
        assert time.monotonic() < deadline, f"{what} not reached within {within:.0f} s"
        time.sleep(every)


def records(stack, token, entity: str, since: str) -> list[dict]:
    """Every record since ``since``, waiting out the 60 reads a minute limit."""
    rows: list[dict] = []
    page = 1
    while True:
        params = {"from": since, "page": page, "page_size": 100}
        r = stack.request("GET", f"/api/v1/records/{entity}", token, params=params)
        if r.status_code == 429:
            time.sleep(float(r.headers.get("Retry-After", 5)))
            continue
        assert r.status_code == 200, f"{entity}: {r.status_code} {r.text[:300]}"
        body = r.json()
        rows += body["data"]
        if page * 100 >= body["meta"]["total"]:
            return rows
        page += 1


def test_i8_two_workers_process_every_clip_once(stack):
    ops = stack.user_token(OPS)
    found = len(live_counters(deployment(stack, ops)))
    if found < 2:
        pytest.skip(f"needs 2 live C3 workers, found {found} (--scale c3-worker=2)")
    wait_until(lambda: idle(deployment(stack, ops)), 180, "an empty queue before the test")
    time.sleep(SETTLE_S)
    before = live_counters(deployment(stack, ops))
    assert len(before) >= 2, before

    since = (datetime.now(UTC) - timedelta(seconds=60)).isoformat()
    ids = {stack.upload_clip(FEED, CLIP) for _ in range(CLIPS)}
    assert len(ids) == CLIPS

    def finished():
        mine = [row for row in records(stack, ops, "clips", since) if row["id"] in ids]
        done = [row for row in mine if row["status"] in ("analyzed", "failed")]
        return done if len(done) == CLIPS else None

    clips = wait_until(finished, 180, f"all {CLIPS} clips finished")
    not_analysed = {c["id"]: c.get("error") for c in clips if c["status"] != "analyzed"}
    assert not not_analysed, not_analysed
    claimed_again = {c["id"]: c.get("attempts") for c in clips if c.get("attempts") != 1}
    assert not claimed_again, f"claimed more than once (media_id: attempts): {claimed_again}"

    per_clip = Counter(
        row["media_id"]
        for row in records(stack, ops, "detections", since)
        if row["media_id"] in ids
    )
    assert per_clip == Counter(dict.fromkeys(ids, 1)), per_clip

    def rise() -> dict[str, int]:
        now = live_counters(deployment(stack, ops))
        assert set(before) <= set(now), f"a worker stopped reporting: {before} then {now}"
        return {worker: count - before.get(worker, 0) for worker, count in now.items()}

    wait_until(lambda: sum(rise().values()) >= CLIPS, 40, f"processed counters rising by {CLIPS}")
    time.sleep(SETTLE_S)  # a clip processed twice would show up as a total above CLIPS
    risen = rise()
    print(f"processed per worker: {risen}")
    assert sum(risen.values()) == CLIPS, risen
    assert sum(n > 0 for n in risen.values()) >= 2, f"one worker took every clip: {risen}"
    assert idle(deployment(stack, ops))
