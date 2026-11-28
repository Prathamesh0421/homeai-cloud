"""I-6 tenant isolation (docs/05 §4), C1's endpoints.

The Sunrise owner (tenant Sunrise, house Pine) calls every C1 list endpoint, with and without
filters that point at Acme, and must never get an Acme row. Reading an Acme house, room list,
feed, clip or playback URL by id gives 404 (C1 reports out-of-scope rows as missing, so their
existence does not leak: C1 plan §4.3), and staff-only routes give 403 before any lookup. The
same checks run for the Oak owner against Maple, i.e. house isolation inside one tenant.

Each list check also asserts the caller does see their own rows, so an empty answer from a broken
endpoint cannot pass. The two clips (one Maple, one Pine) are uploaded by the device uploader.
"""

from __future__ import annotations

import pytest
import seed_ids

pytestmark = pytest.mark.integration

ACME = seed_ids.TENANTS["acme"]
SUNRISE = seed_ids.TENANTS["sunrise"]
MAPLE = seed_ids.HOUSES["maple"][0]
OAK = seed_ids.HOUSES["oak"][0]
PINE = seed_ids.HOUSES["pine"][0]
MAPLE_FEED = seed_ids.FEEDS["maple_kitchen_mic"][0]
MAPLE_ROOM = seed_ids.room_id("maple", "Kitchen")
PINE_FEED = seed_ids.FEEDS["pine_kitchen_mic"][0]

# caller -> (their tenant, their house, the house they must not see)
CALLERS = {
    "owner.sun@sunrise.test": (SUNRISE, PINE, MAPLE),  # other tenant
    "owner.oak@acme.test": (ACME, OAK, MAPLE),  # same tenant, other house
}


@pytest.fixture(scope="module")
def clips(stack) -> dict[str, str]:
    """A fresh clip in Maple (the house nobody here may see) and one in Pine."""
    return {
        "maple": stack.upload_clip("maple_kitchen_mic", "silence.wav"),
        "pine": stack.upload_clip("pine_kitchen_mic", "silence.wav"),
    }


def rows(stack, token: str, path: str, **params) -> list[dict]:
    """Every row of a C1 list endpoint (follows the pages)."""
    out: list[dict] = []
    page = 1
    while True:
        body = stack.call("GET", path, token, params={**params, "page": page, "page_size": 100})
        out += body["data"]
        if len(out) >= body["meta"]["total"] or not body["data"]:
            return out
        page += 1


@pytest.mark.parametrize("email", CALLERS)
def test_lists_show_only_the_callers_house(stack, clips, email):
    tenant, own_house, other = CALLERS[email]
    token = stack.user_token(email)
    # A filter on another tenant or house must not widen the scope (tenant_id is cloud_staff only).
    variants = [{}, {"tenant_id": ACME}, {"tenant_id": SUNRISE}]

    for params in variants:
        houses = rows(stack, token, "/api/v1/houses", **params)
        assert {h["house_id"] for h in houses} == {own_house}, (params, houses)
        assert {h["tenant_id"] for h in houses} == {tenant}

        feeds = rows(stack, token, "/api/v1/feeds", include_archived=True, **params)
        assert feeds, f"{email} sees no feeds at all with {params}"
        assert {f["house_id"] for f in feeds} == {own_house}, (params, feeds)
        assert {f["tenant_id"] for f in feeds} == {tenant}

        listed = rows(stack, token, "/api/v1/clips", **params)
        assert {c["house_id"] for c in listed} <= {own_house}, (params, listed)
        assert clips["maple"] not in {c["media_id"] for c in listed}

    # Filtering straight onto the other house finds nothing.
    assert rows(stack, token, "/api/v1/feeds", house_id=other) == []
    assert rows(stack, token, "/api/v1/clips", house_id=other) == []
    assert rows(stack, token, "/api/v1/clips", feed_id=MAPLE_FEED) == []
    assert rows(stack, token, "/api/v1/feeds", room_id=MAPLE_ROOM) == []


def test_sunrise_owner_sees_their_own_clip(stack, clips):
    """The positive half for clips: Pine's new clip is listed and readable."""
    token = stack.user_token("owner.sun@sunrise.test")
    listed = rows(stack, token, "/api/v1/clips", feed_id=PINE_FEED)
    assert clips["pine"] in {c["media_id"] for c in listed}
    detail = stack.call("GET", f"/api/v1/clips/{clips['pine']}", token)["data"]
    assert detail["tenant_id"] == SUNRISE
    assert detail["house_id"] == PINE


@pytest.mark.parametrize("email", CALLERS)
def test_reading_maple_by_id_is_404(stack, clips, email):
    token = stack.user_token(email)
    maple_owner = stack.user_token("owner.maple@acme.test")
    for path in (
        f"/api/v1/houses/{MAPLE}",
        f"/api/v1/houses/{MAPLE}/rooms",
        f"/api/v1/feeds/{MAPLE_FEED}",
        f"/api/v1/clips/{clips['maple']}",
        f"/api/v1/clips/{clips['maple']}/playback-url",
    ):
        # Control: the row exists and Maple's own owner may read it, so a 404 below is scoping.
        ok = stack.request("GET", path, maple_owner)
        assert ok.status_code == 200, f"control GET {path} -> {ok.status_code}: {ok.text[:300]}"
        r = stack.request("GET", path, token)
        assert r.status_code == 404, f"{email} GET {path} -> {r.status_code}: {r.text[:300]}"
        assert MAPLE not in r.text and ACME not in r.text, f"{path} leaks ids: {r.text[:300]}"


@pytest.mark.parametrize("email", CALLERS)
def test_owner_cannot_change_maple(stack, email):
    """Writes and staff reads are refused (403 role check) and Maple is unchanged afterwards."""
    token = stack.user_token(email)
    iot = stack.user_token("iot@acme.test")
    before = stack.call("GET", f"/api/v1/feeds/{MAPLE_FEED}", iot)["data"]
    house_before = stack.call("GET", f"/api/v1/houses/{MAPLE}", iot)["data"]

    attempts = [
        ("GET", "/api/v1/feeds/stats", {"params": {"house_id": MAPLE}}),
        ("GET", f"/api/v1/feeds/{MAPLE_FEED}/config-versions", {}),
        ("PATCH", f"/api/v1/houses/{MAPLE}", {"json": {"name": "hijacked"}}),
        ("DELETE", f"/api/v1/houses/{MAPLE}", {}),
        ("POST", f"/api/v1/houses/{MAPLE}/rooms", {"json": {"name": "Hijacked"}}),
        ("PATCH", f"/api/v1/rooms/{MAPLE_ROOM}", {"json": {"name": "Hijacked"}}),
        ("DELETE", f"/api/v1/rooms/{MAPLE_ROOM}", {}),
        ("PATCH", f"/api/v1/feeds/{MAPLE_FEED}", {"json": {"name": "hijacked"}}),
        ("PATCH", f"/api/v1/feeds/{MAPLE_FEED}/status", {"json": {"is_enabled": False}}),
        ("PUT", f"/api/v1/feeds/{MAPLE_FEED}/config", {"json": {"sample_rate_hz": 8000}}),
        ("DELETE", f"/api/v1/feeds/{MAPLE_FEED}", {}),
        ("POST", f"/api/v1/feeds/{MAPLE_FEED}/config-versions/1/restore", {}),
        (
            "POST",
            "/api/v1/feeds",
            {"json": {"house_id": MAPLE, "name": "x", "media_kind": "audio"}},
        ),
    ]
    for method, path, kwargs in attempts:
        r = stack.request(method, path, token, **kwargs)
        assert r.status_code == 403, f"{email} {method} {path} -> {r.status_code}: {r.text[:300]}"

    after = stack.call("GET", f"/api/v1/feeds/{MAPLE_FEED}", iot)["data"]
    for key in ("name", "is_enabled", "status", "config_version", "archived_at"):
        assert after.get(key) == before.get(key), key
    house_after = stack.call("GET", f"/api/v1/houses/{MAPLE}", iot)["data"]
    assert house_after["name"] == house_before["name"]


def test_ingest_into_maple_needs_the_device_scope(stack):
    """An owner's user token cannot push clips into any feed (ingest is service-only)."""
    token = stack.user_token("owner.sun@sunrise.test")
    r = stack.request(
        "POST",
        "/api/v1/ingest/clip",
        token,
        data={"feed_id": MAPLE_FEED, "media_kind": "audio", "captured_at": "2026-11-28T00:00:00Z"},
        files={"file": ("x.wav", b"RIFF", "audio/wav")},
    )
    assert r.status_code == 403, r.text[:300]
