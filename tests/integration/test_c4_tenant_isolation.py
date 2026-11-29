"""I-6 tenant isolation (docs/05 §4), C4's endpoints.

The Sunrise owner (tenant Sunrise, house Pine) and the Oak owner (tenant Acme, house Oak) call
C4 with and without filters that point at Maple, and must never see Maple settings, contacts, or
dashboard data for Maple. C4's ``assert_house`` answers **403** (not C1's 404) for another house;
ids are random UUIDs and the body carries no Maple data.

Staff-only routes (tenants / user admin) are 403 for owners before any lookup. Each scoped check
also has a positive half: the Maple owner can read their own settings and contacts.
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
MAPLE_CONTACT = seed_ids.MAPLE_CONTACTS[0]

MAPLE_OWNER = "owner.maple@acme.test"
SUN_OWNER = "owner.sun@sunrise.test"
OPS = "ops@homeai.test"

# caller -> (their house, the house they must not see)
CALLERS = {
    SUN_OWNER: (PINE, MAPLE),  # other tenant
    "owner.oak@acme.test": (OAK, MAPLE),  # same tenant, other house
}


def no_maple_data(text: str) -> bool:
    return MAPLE not in text and "Maple" not in text


@pytest.mark.parametrize("email", CALLERS)
def test_dashboard_summary_rejects_maple_house(stack, email):
    """Owners cannot widen summary to Maple via ``house_id`` (403); their own house works."""
    own_house, _other = CALLERS[email]
    token = stack.user_token(email)

    r = stack.request("GET", "/api/v1/dashboard/summary", token, params={"house_id": MAPLE})
    assert r.status_code == 403, f"{email} summary house=Maple -> {r.status_code}: {r.text[:300]}"
    assert no_maple_data(r.text), r.text

    # tenant_id is ignored for owners; they keep their own fence.
    ok = stack.request(
        "GET",
        "/api/v1/dashboard/summary",
        token,
        params={"tenant_id": ACME, "house_id": own_house},
    )
    assert ok.status_code == 200, ok.text[:300]
    data = ok.json()["data"]
    recent = data.get("recent_alerts") or []
    if isinstance(recent, list):
        assert all(a.get("house_id") != MAPLE for a in recent if isinstance(a, dict)), recent


def test_maple_owner_sees_own_summary_and_contacts(stack):
    """Positive half: Maple owner reads summary and emergency contacts for Maple."""
    token = stack.user_token(MAPLE_OWNER)
    summary = stack.call("GET", "/api/v1/dashboard/summary", token, params={"house_id": MAPLE})[
        "data"
    ]
    assert summary is not None

    contacts = stack.call("GET", f"/api/v1/houses/{MAPLE}/emergency-contacts", token)["data"]
    assert {c["contact_id"] for c in contacts} >= {MAPLE_CONTACT}
    settings = stack.call("GET", f"/api/v1/houses/{MAPLE}/settings", token)["data"]
    assert "enabled_services" in settings
    assert "sensitivity" in settings


@pytest.mark.parametrize("email", CALLERS)
def test_maple_settings_and_contacts_are_403(stack, email):
    token = stack.user_token(email)
    maple = stack.user_token(MAPLE_OWNER)

    # Control: Maple owner can read settings and the contact list.
    assert stack.request("GET", f"/api/v1/houses/{MAPLE}/settings", maple).status_code == 200
    before = stack.call("GET", f"/api/v1/houses/{MAPLE}/emergency-contacts", maple)["data"]
    assert before
    settings_body = {
        "enabled_services": ["fire_safety", "intrusion"],
        "sensitivity": "medium",
    }

    for method, path, body in (
        ("GET", f"/api/v1/houses/{MAPLE}/settings", None),
        ("PUT", f"/api/v1/houses/{MAPLE}/settings", settings_body),
        ("GET", f"/api/v1/houses/{MAPLE}/emergency-contacts", None),
        (
            "POST",
            f"/api/v1/houses/{MAPLE}/emergency-contacts",
            {"name": "Intruder", "email": "x@example.test", "contact_type": "family"},
        ),
        (
            "PUT",
            f"/api/v1/houses/{MAPLE}/emergency-contacts/order",
            {"contact_ids": [c["contact_id"] for c in before]},
        ),
    ):
        r = stack.request(method, path, token, json=body)
        assert r.status_code == 403, f"{email} {method} {path} -> {r.status_code}: {r.text[:300]}"
        assert no_maple_data(r.text), r.text

    after = stack.call("GET", f"/api/v1/houses/{MAPLE}/emergency-contacts", maple)["data"]
    assert [c["contact_id"] for c in after] == [c["contact_id"] for c in before]


@pytest.mark.parametrize("email", CALLERS)
def test_maple_contact_by_id_is_403_and_unchanged(stack, email):
    token = stack.user_token(email)
    maple = stack.user_token(MAPLE_OWNER)
    path = f"/api/v1/emergency-contacts/{MAPLE_CONTACT}"

    before = stack.call("GET", f"/api/v1/houses/{MAPLE}/emergency-contacts", maple)["data"]
    target = next(c for c in before if c["contact_id"] == MAPLE_CONTACT)

    r = stack.request("PATCH", path, token, json={"name": "Hijacked"})
    assert r.status_code == 403, f"{email} PATCH {path} -> {r.status_code}: {r.text[:300]}"
    assert no_maple_data(r.text), r.text

    r = stack.request("DELETE", path, token)
    assert r.status_code == 403, f"{email} DELETE {path} -> {r.status_code}: {r.text[:300]}"
    assert no_maple_data(r.text), r.text

    after = stack.call("GET", f"/api/v1/houses/{MAPLE}/emergency-contacts", maple)["data"]
    still = next(c for c in after if c["contact_id"] == MAPLE_CONTACT)
    assert still["name"] == target["name"]
    assert len(after) == len(before)


@pytest.mark.parametrize("email", CALLERS)
def test_auth_me_house_ids_are_only_the_callers(stack, email):
    own_house, _other = CALLERS[email]
    me = stack.call("GET", "/api/v1/auth/me", stack.user_token(email))["data"]
    house_ids = set((me.get("user") or {}).get("house_ids") or ())
    assert house_ids == {own_house}, me
    assert MAPLE not in house_ids
    # houses[] on /auth/me must match the same fence.
    assert {h["house_id"] for h in me.get("houses") or []} == {own_house}, me


@pytest.mark.parametrize("email", CALLERS)
def test_staff_tenant_routes_are_403_for_owners(stack, email):
    token = stack.user_token(email)
    for method, path, body in (
        ("GET", "/api/v1/tenants", None),
        ("POST", "/api/v1/tenants", {"name": "Evil Co", "timezone": "America/Los_Angeles"}),
        ("GET", f"/api/v1/tenants/{ACME}/users", None),
        (
            "POST",
            f"/api/v1/tenants/{ACME}/users",
            {
                "email": "intruder@acme.test",
                "password": "NotAllowed!1",
                "display_name": "Intruder",
                "role": "house_owner",
                "house_ids": [MAPLE],
            },
        ),
    ):
        r = stack.request(method, path, token, json=body)
        assert r.status_code == 403, f"{email} {method} {path} -> {r.status_code}: {r.text[:300]}"

    # Control: cloud staff can still list tenants.
    staff = stack.call("GET", "/api/v1/tenants", stack.user_token(OPS))["data"]
    assert any(t.get("tenant_id") == ACME for t in staff)
