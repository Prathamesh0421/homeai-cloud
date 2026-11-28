"""E2E-1 "Night-time intrusion at Maple St" (docs/05 §5), through the gateway with real clips.

1. Ops looks up the tenant's intrusion rule; the owner sets quiet hours around *now* (the
   scenario's 22:00-07:00, shifted so the test runs at any time of day) and puts the contacts in
   a known order.
2. The device uploader sends ``glass_break.wav`` to Maple's Kitchen Mic (C1). The scenario says
   "Living"; the seed has no Living feed, and the room does not change any step.
3. C3 classifies it as glass_break above the intrusion threshold and hands it to C2, which raises
   one ``intrusion`` alert (high) despite quiet hours.
4. C2 emails the contacts in priority order (SNS on LocalStack, or the log notifier), each with a
   signed link; contact #1's link opens the public Alert View with the clip.
5. The owner sees the alert in their open alerts within 15 s of the upload, plays the clip from
   C1, acknowledges and resolves it.
6. The System Dashboard (C4) lists it under recent alerts and counts it; C3's Records show the
   detection; the Data Dictionary is published; an integrity check reports nothing about this clip.

Maple's settings and contact order are restored afterwards (the ``maple`` fixture from I-2/I-3).
"""

from __future__ import annotations

import time

import httpx
import pytest
from stack import DEMO_CLIPS
from test_c2_detections import (  # noqa: F401  (maple is a fixture)
    ACME,
    MAPLE,
    OPS,
    OWNER,
    alert,
    contacts,
    maple,
    put_settings,
    quiet_window_around_now,
    reorder,
    threshold,
)

pytestmark = pytest.mark.integration

FEED = "maple_kitchen_mic"
CLIP = "glass_break.wav"
OVERVIEW_WITHIN = 15.0  # docs/05 §5 step 5


def download(url: str) -> bytes:
    r = httpx.get(url, timeout=15, follow_redirects=True)
    assert r.status_code == 200, f"{url[:120]}... -> {r.status_code}"
    return r.content


def open_alerts(stack, owner: str) -> set[str]:
    page = stack.call(
        "GET",
        "/api/v1/alerts",
        owner,
        params={"house_id": MAPLE, "status": "open", "page_size": 100},
    )["data"]
    return {a["alert_id"] for a in page}


def open_alert_for(stack, owner: str, media_id: str, before: set[str], deadline: float) -> dict:
    """Polls the owner's open alerts (Home Overview) until a new one is for ``media_id`` (the
    list has no media_id, so each new alert's detail is checked)."""
    checked: set[str] = set()
    while True:
        for alert_id in open_alerts(stack, owner) - before - checked:
            checked.add(alert_id)
            detail = alert(stack, alert_id)
            if detail["media_id"] == media_id:
                return detail
        if time.monotonic() > deadline:
            pytest.fail(f"no open alert for clip {media_id} on Maple within the deadline")
        time.sleep(0.5)


def published_dictionary(stack, ops: str) -> dict:
    """The latest Data Dictionary; on a fresh stack with none published yet, ops generates one
    from the live schemas first (version ``e2e-1``, as the Data Dictionary page's Generate does)."""
    r = stack.request("GET", "/api/v1/data-dictionary", ops)
    if r.status_code == 404:
        made = stack.request(
            "POST", "/api/v1/data-dictionary", ops, json={"version": "e2e-1", "generate": True}
        )
        assert made.status_code in (201, 409), made.text
        r = stack.request("GET", "/api/v1/data-dictionary", ops)
    assert r.status_code == 200, r.text
    return r.json()["data"]


def integrity_findings(stack, ops: str) -> list[dict]:
    """Runs an Acme integrity check (C3) and returns its findings."""
    deadline = time.monotonic() + 60
    while True:
        r = stack.request("POST", "/api/v1/integrity-checks", ops, params={"tenant_id": ACME})
        if r.status_code == 202:
            report_id = r.json()["data"]["report_id"]
            break
        assert r.status_code == 409, r.text  # another check is running: wait for it
        assert time.monotonic() < deadline, "integrity check stayed busy for 60 s"
        time.sleep(2)
    while True:
        report = stack.call("GET", f"/api/v1/integrity-reports/{report_id}", ops)["data"]
        if report["status"] != "running":
            assert report["status"] == "done", report
            return report["findings"] or []
        assert time.monotonic() < deadline, f"integrity report {report_id} still running"
        time.sleep(1)


def test_e2e1_night_time_intrusion_at_maple(stack, maple):  # noqa: F811
    owner = stack.user_token(OWNER)
    ops = stack.user_token(OPS)

    # 1. Ops' intrusion rule; owner's quiet hours (now inside them) and contact order.
    intrusion_min = threshold(stack, "intrusion", "medium")
    order = contacts(stack)
    assert len(order) >= 2, f"Maple needs at least two emergency contacts: {order}"
    reorder(stack, order)
    put_settings(stack, quiet=quiet_window_around_now())

    # 2. Device upload to C1.
    before = open_alerts(stack, owner)
    started = time.monotonic()
    media_id = stack.upload_clip(FEED, CLIP)

    # 5 (timed from the upload). The owner's open alerts show it within 15 s.
    listed = open_alert_for(stack, owner, media_id, before, started + OVERVIEW_WITHIN)
    seen_after = time.monotonic() - started
    maple.append(listed["alert_id"])  # resolved by the fixture if anything below fails
    print(f"alert {listed['alert_id']} on the owner's overview {seen_after:.1f} s after upload")

    # 3. C3's detection and C2's alert: intrusion, high, raised in quiet hours.
    detection = stack.wait_for_detection(media_id, owner, within=30)
    print(f"{CLIP}: {detection['top_label']} {detection['top_confidence']:.3f}")
    assert detection["top_label"] == "glass_break", detection
    assert detection["top_confidence"] >= intrusion_min, (detection, intrusion_min)
    got = alert(stack, listed["alert_id"])
    assert (got["alert_type_code"], got["severity"], got["status"]) == ("intrusion", "high", "open")
    assert (got["detection_id"], got["media_id"]) == (detection["id"], media_id)
    assert got["house_id"] == MAPLE

    # 4. Emails to contact #1 then #2 (priority order), each with a signed link.
    emails = sorted(
        (n for n in got["notifications"] if n["channel"] == "email"), key=lambda n: n["priority"]
    )
    assert [n["contact_id"] for n in emails] == order, emails
    assert all(n["status"] == "sent" for n in emails), emails
    links = [n["view_link"] for n in emails if n.get("view_link")]
    assert links, f"no view link on the emails (DEMO_MODE=1?): {emails}"
    token = links[0].rstrip("/").split("/")[-1]
    view = httpx.get(f"{stack.base_url.rstrip('/')}/api/v1/alert-view/{token}", timeout=10)
    assert view.status_code == 200, view.text
    public = view.json()["data"]
    assert (public["severity"], public["status"]) == ("high", "open"), public
    stored = (DEMO_CLIPS / CLIP).read_bytes()
    assert public["clip_url"] and download(public["clip_url"]) == stored

    # 5. Alert Detail: play the clip (C1), acknowledge, resolve.
    playback = stack.call("GET", f"/api/v1/clips/{media_id}/playback-url", owner)["data"]
    assert download(playback["url"]) == stored
    for action, status in (("acknowledge", "acknowledged"), ("resolve", "resolved")):
        stack.call("POST", f"/api/v1/alerts/{got['alert_id']}/{action}", owner, json={})
        assert alert(stack, got["alert_id"])["status"] == status

    # 6. System Dashboard (C4): in recent alerts and counted.
    summary = stack.call(
        "GET", "/api/v1/dashboard/summary", owner, params={"house_id": MAPLE, "range": "24h"}
    )
    assert summary["meta"]["unavailable"] == [], summary["meta"]
    data = summary["data"]
    recent = {a["alert_id"]: a for a in data["recent_alerts"]}
    assert got["alert_id"] in recent, data["recent_alerts"]
    assert recent[got["alert_id"]]["status"] == "resolved"
    assert data["alerts_by_severity"]["high"] >= 1
    assert data["kpis"]["clips_classified"] >= 1

    # 6. C3: Records show the detection, the Data Dictionary is published, integrity is clean
    # for this clip.
    record = stack.call("GET", f"/api/v1/records/detections/{detection['id']}", ops)["data"]
    assert (record["media_id"], record["top_label"]) == (media_id, "glass_break")
    dictionary = published_dictionary(stack, ops)
    components = {c["component"] for c in dictionary["components"] if c["entities"]}
    assert {"c1", "c2", "c3", "c4"} <= {c.lower() for c in components}, components
    ours = {media_id, detection["id"]}
    about_this_clip = [
        f
        for f in integrity_findings(stack, ops)
        if f["entity_id"] in ours or ours & {str(v) for v in f["detail"].values()}
    ]
    assert about_this_clip == [], about_this_clip
