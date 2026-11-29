"""I-6 tenant isolation (docs/05 §4), C2's endpoints.

The Sunrise owner (tenant Sunrise, house Pine) and the Oak owner (tenant Acme, house Oak: house
isolation inside one tenant) call C2 with and without filters that point at Maple, and must never
see a Maple alert. A real alert is raised in Maple and one in Pine (glass_break.wav through
C1 -> C3 -> C2), so every list check also has a positive half: the Sunrise owner does see Pine's.

Reading or acting on Maple's alert by id is 403 (C2 plan §4.4 ``assert_house``: unlike C1, C2
answers 403, not 404, for an alert of another house; ids are random UUIDs and the body carries no
Maple data). Staff-only routes (rules, defaults, subscription sync) are 403 for owners before any
lookup, and ``POST /alerts/evaluate`` needs the ``alerts:evaluate`` service scope.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import seed_ids

pytestmark = pytest.mark.integration

ACME = seed_ids.TENANTS["acme"]
SUNRISE = seed_ids.TENANTS["sunrise"]
MAPLE = seed_ids.HOUSES["maple"][0]
OAK = seed_ids.HOUSES["oak"][0]
PINE = seed_ids.HOUSES["pine"][0]

MAPLE_OWNER = "owner.maple@acme.test"
SUN_OWNER = "owner.sun@sunrise.test"
OPS = "ops@homeai.test"

# caller -> (their house, the house they must not see)
CALLERS = {
    SUN_OWNER: (PINE, MAPLE),  # other tenant
    "owner.oak@acme.test": (OAK, MAPLE),  # same tenant, other house
}


def raise_alert(stack, feed: str, owner: str) -> str:
    """glass_break.wav in ``feed``; C3 hands it to C2, which raises an intrusion alert. Sending
    the stored detection again answers ``duplicate`` with that alert's id."""
    detection = stack.wait_for_detection(
        stack.upload_clip(feed, "glass_break.wav"), stack.user_token(owner), within=120
    )
    body = stack.evaluate(detection).json()["data"]
    assert body["decision"] == "alert", f"{feed}: no alert for {detection}: {body}"
    return body["alert_id"]


@pytest.fixture(scope="module")
def alerts(stack):
    raised = {
        "maple": raise_alert(stack, "maple_kitchen_mic", MAPLE_OWNER),
        "pine": raise_alert(stack, "pine_kitchen_mic", SUN_OWNER),
    }
    yield raised
    # Leave the stack as found: each owner closes their own alert.
    for key, owner in (("maple", MAPLE_OWNER), ("pine", SUN_OWNER)):
        token = stack.user_token(owner)
        status = stack.call("GET", f"/api/v1/alerts/{raised[key]}", token)["data"]["status"]
        for action in {"open": ("acknowledge", "resolve"), "acknowledged": ("resolve",)}.get(
            status, ()
        ):
            stack.call("POST", f"/api/v1/alerts/{raised[key]}/{action}", token, json={})


def rows(stack, token: str, path: str, **params) -> list[dict]:
    """Every row of a C2 list endpoint (follows the pages)."""
    out: list[dict] = []
    page = 1
    while True:
        body = stack.call("GET", path, token, params={**params, "page": page, "page_size": 100})
        out += body["data"]
        if len(out) >= body["meta"]["total"] or not body["data"]:
            return out
        page += 1


def no_maple_data(text: str) -> bool:
    return MAPLE not in text and "Maple" not in text


@pytest.mark.parametrize("email", CALLERS)
def test_alert_lists_show_only_the_callers_house(stack, alerts, email):
    own_house, other = CALLERS[email]
    token = stack.user_token(email)
    # tenant_id is for cloud staff and services only; house_id cannot widen an owner's scope.
    for params in ({}, {"tenant_id": ACME}, {"tenant_id": SUNRISE}, {"house_id": other}):
        listed = rows(stack, token, "/api/v1/alerts", **params)
        assert {a["house_id"] for a in listed} <= {own_house}, (params, listed)
        assert alerts["maple"] not in {a["alert_id"] for a in listed}
    assert rows(stack, token, "/api/v1/alerts", house_id=other) == []


def test_sunrise_owner_sees_their_own_alert(stack, alerts):
    """The positive half: Pine's alert is listed, readable and counted for its owner."""
    token = stack.user_token(SUN_OWNER)
    assert alerts["pine"] in {a["alert_id"] for a in rows(stack, token, "/api/v1/alerts")}
    detail = stack.call("GET", f"/api/v1/alerts/{alerts['pine']}", token)["data"]
    assert detail["house_id"] == PINE
    assert detail["tenant_id"] == SUNRISE


@pytest.mark.parametrize("email", CALLERS)
def test_stats_count_only_the_callers_house(stack, alerts, email):
    own_house, other = CALLERS[email]
    token = stack.user_token(email)
    now = datetime.now(UTC)
    window = {
        "group_by": "house",
        "from": (now - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "to": (now + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    for params in ({}, {"tenant_id": ACME}, {"house_id": other}):
        r = stack.request("GET", "/api/v1/alerts/stats", token, params={**window, **params})
        assert r.status_code == 200, r.text
        assert {b["key"] for b in r.json()["data"]} <= {own_house}, (params, r.text)
        assert no_maple_data(r.text), (params, r.text)
    if email == SUN_OWNER:  # Pine's alert from the fixture is in the window
        buckets = stack.call("GET", "/api/v1/alerts/stats", token, params=window)["data"]
        assert {b["key"]: b["count"] for b in buckets}.get(PINE, 0) >= 1


@pytest.mark.parametrize("email", CALLERS)
def test_maple_alert_by_id_is_403_and_unchanged(stack, alerts, email):
    token = stack.user_token(email)
    maple = stack.user_token(MAPLE_OWNER)
    path = f"/api/v1/alerts/{alerts['maple']}"
    # Control: the alert exists and Maple's owner may read it, so the 403 below is scoping.
    before = stack.call("GET", path, maple)["data"]
    assert before["status"] == "open"

    r = stack.request("GET", path, token)
    assert r.status_code == 403, f"{email} GET {path} -> {r.status_code}: {r.text[:300]}"
    assert no_maple_data(r.text), r.text

    for action, body in (
        ("acknowledge", {"note": "not mine"}),
        ("resolve", {}),
        ("false-positive", {"reason": "not mine"}),
    ):
        r = stack.request("POST", f"{path}/{action}", token, json=body)
        assert r.status_code == 403, f"{email} {action} -> {r.status_code}: {r.text[:300]}"
        assert no_maple_data(r.text), r.text

    after = stack.call("GET", path, maple)["data"]
    assert after["status"] == "open"
    assert after["timeline"] == before["timeline"]


@pytest.mark.parametrize("email", CALLERS)
def test_staff_routes_are_403_for_owners(stack, email):
    token = stack.user_token(email)
    rule_id = rows(stack, stack.user_token(OPS), "/api/v1/alert-rules", tenant_id=ACME)[0][
        "rule_id"
    ]
    for method, path, body in (
        ("GET", "/api/v1/alert-rules", None),
        ("GET", f"/api/v1/alert-rules?tenant_id={ACME}", None),
        ("GET", f"/api/v1/alert-rules/{rule_id}", None),
        ("POST", "/api/v1/alert-rules", {"house_id": MAPLE, "alert_type_code": "pet"}),
        ("PUT", f"/api/v1/alert-rules/{rule_id}", {"is_enabled": False}),
        ("DELETE", f"/api/v1/alert-rules/{rule_id}", None),
        ("POST", "/api/v1/alert-rules/defaults", {"tenant_id": ACME}),
        ("POST", "/api/v1/alert-rules/subscriptions/sync", {}),
    ):
        headers = {"If-Match": '"1"'} if method == "PUT" else {}
        r = stack.request(method, path, token, json=body, headers=headers)
        assert r.status_code == 403, f"{email} {method} {path} -> {r.status_code}: {r.text[:300]}"
    # The rule is still there and enabled (nothing above reached it).
    rule = stack.call("GET", f"/api/v1/alert-rules/{rule_id}", stack.user_token(OPS))["data"]
    assert rule["is_enabled"] is True


@pytest.mark.parametrize("email", CALLERS)
def test_owner_token_cannot_evaluate(stack, alerts, email):
    """``POST /alerts/evaluate`` is C3's hand-off: a user token has no ``alerts:evaluate`` scope."""
    r = stack.request(
        "POST",
        "/api/v1/alerts/evaluate",
        stack.user_token(email),
        json={
            "detection_id": "00000000-0000-4000-8000-000000000001",
            "media_id": "00000000-0000-4000-8000-000000000002",
            "house_id": MAPLE,
            "top_label": "glass_break",
            "top_confidence": 0.99,
            "detected_at": datetime.now(UTC).isoformat(),
        },
    )
    assert r.status_code == 403, f"{email} evaluate -> {r.status_code}: {r.text[:300]}"
