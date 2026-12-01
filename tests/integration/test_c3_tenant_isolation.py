"""I-6 tenant isolation (docs/05 §4), C3's endpoints.

The Sunrise owner (tenant Sunrise, house Pine) and the Oak owner (tenant Acme, house Oak: house
isolation inside one tenant) read C3's records, detection stats and activity patterns with and
without filters that point at Maple, and must never get Maple data. A fresh ``glass_break.wav``
detection (and its alert) is made in Maple and one in Pine, so every check also has a control or a
positive half: Maple's owner can read the rows the others must not see. ``iot@acme.test`` sees all
of Acme and nothing of Sunrise, and cloud staff see both unless ``tenant_id`` narrows them.

A record of another house read by id is **404**, as in C1 (C2 answers 403): C3 reports an
out-of-scope row as missing. Staff-only routes and a service token without ``records:read`` are 403.

C3 allows 60 record reads a minute per caller, so ``Records`` paces itself well under that and
prints what each caller sent.
"""

from __future__ import annotations

import time
from collections import Counter, defaultdict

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

MAPLE_OWNER = "owner.maple@acme.test"
SUN_OWNER = "owner.sun@sunrise.test"
IOT = "iot@acme.test"
OPS = "ops@homeai.test"
NO_RECORDS_CLIENT = "device-uploader"  # a service token with ingest:write only

# caller -> (their tenant, their house)
OWNERS = {
    SUN_OWNER: (SUNRISE, PINE),  # other tenant than Maple
    "owner.oak@acme.test": (ACME, OAK),  # same tenant, other house
}

# entity -> the field that identifies a row
ENTITIES = {
    "houses": "house_id",
    "rooms": "room_id",
    "feeds": "feed_id",
    "clips": "id",
    "detections": "id",
    "alerts": "alert_id",
    "activity_patterns": "id",
}
SEEDED = ("houses", "rooms", "feeds")  # every house has these without any upload
# Field filters that point into Maple (only these entities can filter by room or feed).
MAPLE_FILTERS = {
    "feeds": f"room_id:{MAPLE_ROOM}",
    "clips": f"feed_id:{MAPLE_FEED}",
    "detections": f"room_id:{MAPLE_ROOM}",
    "activity_patterns": f"room_id:{MAPLE_ROOM}",
}
MISSING = "00000000-0000-4000-8000-000000000001"  # no such clip: a 403 must come before a 404

BUDGET = 50  # record reads per caller in any 60 s; C3 allows 60 per fixed minute


class Records:
    """``GET /api/v1/records/...`` paced per caller, so no test can fail on the rate limit."""

    def __init__(self, stack) -> None:
        self.stack = stack
        self.sent: dict[str, list[float]] = defaultdict(list)
        self.rejected: Counter = Counter()
        self.waited = 0.0

    def _wait(self, seconds: float) -> None:
        self.waited += seconds
        time.sleep(seconds)

    def get(self, caller: str, token: str, path: str, **params):
        while True:
            now = time.monotonic()
            recent = [t for t in self.sent[caller] if now - t < 60]
            if len(recent) >= BUDGET:
                self._wait(60.5 - (now - recent[-BUDGET]))
                continue
            self.sent[caller].append(time.monotonic())
            r = self.stack.request("GET", f"/api/v1/records/{path}", token, params=params)
            if r.status_code != 429:
                return r
            # Another process used this caller's minute (an earlier run): wait and send again.
            self.rejected[caller] += 1
            self._wait(float(r.headers.get("Retry-After", 5)) + 0.5)

    def page(self, caller: str, token: str, entity: str, **params) -> tuple[list[dict], int]:
        """The newest 100 rows and the total."""
        r = self.get(caller, token, entity, page_size=100, **params)
        assert r.status_code == 200, f"{caller} {entity} {params} -> {r.status_code}: {r.text}"
        body = r.json()
        return body["data"], body["meta"]["total"]

    def summary(self) -> str:
        lines = [f"records reads (budget {BUDGET}, limit 60 per minute):"]
        for caller, times in sorted(self.sent.items()):
            busiest = max(sum(0 <= t - start < 60 for t in times) for start in times)
            lines.append(
                f"  {caller}: total={len(times)} most in any 60 s={busiest} "
                f"429={self.rejected[caller]}"
            )
        lines.append(f"  waited {self.waited:.0f} s for the budget")
        return "\n".join(lines)


@pytest.fixture(scope="module")
def records(stack):
    paced = Records(stack)
    yield paced
    print("\n" + paced.summary())


def token_for(stack, caller: str) -> str:
    return stack.user_token(caller)


def make_detection(stack, records: Records, house: str, feed: str, owner: str) -> dict:
    """Upload ``glass_break.wav``, wait for C3, and return the ids it created in this house."""
    token = token_for(stack, owner)
    media_id = stack.upload_clip(feed, "glass_break.wav")
    deadline = time.monotonic() + 180
    while True:
        r = records.get(owner, token, f"clips/{media_id}")
        event = r.json().get("data", {}) if r.status_code == 200 else {}
        assert event.get("status") != "failed", event
        if event.get("status") == "analyzed" and event.get("handoff_status") == "done":
            break
        assert time.monotonic() < deadline, f"{feed}: clip {media_id} not handed off: {event}"
        time.sleep(3)
    detection = records.get(owner, token, f"detections/{event['detection_id']}").json()["data"]
    # C3 has already handed it to C2; sending it again answers with the same alert's id.
    result = stack.evaluate(detection).json()["data"]
    assert result["decision"] == "alert", f"{feed}: no alert for {detection}: {result}"
    patterns, _ = records.page(owner, token, "activity_patterns", house_id=house)
    pattern = next(p for p in patterns if p["room_id"] == detection["room_id"])
    return {
        "houses": house,
        "rooms": detection["room_id"],
        "feeds": seed_ids.FEEDS[feed][0],
        "clips": media_id,
        "detections": detection["id"],
        "alerts": result["alert_id"],
        "activity_patterns": pattern["id"],
    }


@pytest.fixture(scope="module")
def made(stack, records):
    """``house -> entity -> id`` for one fresh detection in Maple and one in Pine."""
    houses = {
        "maple": (MAPLE, "maple_kitchen_mic", MAPLE_OWNER),
        "pine": (PINE, "pine_kitchen_mic", SUN_OWNER),
    }
    ids = {key: make_detection(stack, records, *args) for key, args in houses.items()}
    yield ids
    # Leave the stack as found: each owner closes their own alert.
    for key, (_, _, owner) in houses.items():
        token = token_for(stack, owner)
        path = f"/api/v1/alerts/{ids[key]['alerts']}"
        status = stack.call("GET", path, token)["data"]["status"]
        for action in {"open": ("acknowledge", "resolve"), "acknowledged": ("resolve",)}.get(
            status, ()
        ):
            stack.call("POST", f"{path}/{action}", token, json={})


def assert_forbidden(r, what: str) -> None:
    assert r.status_code == 403, f"{what} -> {r.status_code}: {r.text[:300]}"
    assert set(r.json()) == {"error"}, f"{what} returns more than an error: {r.text[:300]}"


def assert_only(rows: list[dict], tenant: str, house: str, context) -> None:
    assert {row["house_id"] for row in rows} <= {house}, (context, rows[:3])
    assert {row.get("tenant_id") for row in rows} <= {tenant, None}, (context, rows[:3])


def assert_hidden(records: Records, caller: str, token: str, entity: str, record_id: str) -> None:
    r = records.get(caller, token, f"{entity}/{record_id}")
    assert r.status_code == 404, f"{caller} {entity} by id -> {r.status_code}: {r.text[:300]}"
    assert set(r.json()) == {"error"}, r.text[:300]
    assert r.json()["error"]["code"] == "not_found", r.text[:300]


def stats(stack, token: str, group_by: str, **params):
    return stack.request(
        "GET",
        "/api/v1/detections/stats",
        token,
        params={"group_by": group_by, **params},
    )


def activity(stack, token: str, house: str, **params):
    return stack.request(
        "GET",
        "/api/v1/activity-patterns",
        token,
        params={"house_id": house, "days": 31, **params},
    )


# -- house owners -------------------------------------------------------------------------------


@pytest.mark.parametrize("email", OWNERS)
def test_record_lists_show_only_the_owners_house(stack, records, made, email):
    tenant, own = OWNERS[email]
    token = token_for(stack, email)
    for entity, key in ENTITIES.items():
        plain, total = records.page(email, token, entity)
        assert_only(plain, tenant, own, entity)
        if entity in SEEDED:
            assert plain, f"{email} sees no {entity} at all"
        # Rows past the first page: the unfiltered total must be the own-house total.
        _, own_total = records.page(email, token, entity, house_id=own)
        assert total == own_total, f"{entity}: {total} rows listed, {own_total} in {own}"
        # tenant_id is for cloud staff: an owner naming either tenant changes nothing.
        for named in (ACME, SUNRISE):
            rows, named_total = records.page(email, token, entity, tenant_id=named)
            assert_only(rows, tenant, own, (entity, named))
            assert named_total == total, (entity, named, named_total, total)
        assert made["maple"][entity] not in {row[key] for row in plain}
        # Filters that point at Maple find nothing.
        assert records.page(email, token, entity, house_id=MAPLE) == ([], 0), entity
        if entity in MAPLE_FILTERS:
            found = records.page(email, token, entity, filter=MAPLE_FILTERS[entity])
            assert found == ([], 0), (entity, found)


def test_sunrise_owner_sees_their_own_rows(stack, records, made):
    """The positive half: Pine's new rows are listed and readable for their owner."""
    token = token_for(stack, SUN_OWNER)
    for entity, key in ENTITIES.items():
        rows, _ = records.page(SUN_OWNER, token, entity)
        assert made["pine"][entity] in {row[key] for row in rows}, entity
        r = records.get(SUN_OWNER, token, f"{entity}/{made['pine'][entity]}")
        assert r.status_code == 200, f"{entity}: {r.status_code} {r.text[:300]}"
        assert r.json()["data"]["house_id"] == PINE


@pytest.mark.parametrize("email", OWNERS)
def test_maple_records_by_id_are_404(stack, records, made, email):
    token = token_for(stack, email)
    maple_owner = token_for(stack, MAPLE_OWNER)
    for entity, record_id in made["maple"].items():
        # Control: the row exists and Maple's owner may read it, so the 404 below is scoping.
        ok = records.get(MAPLE_OWNER, maple_owner, f"{entity}/{record_id}")
        assert ok.status_code == 200, f"control {entity} -> {ok.status_code}: {ok.text[:300]}"
        assert_hidden(records, email, token, entity, record_id)


@pytest.mark.parametrize("email", OWNERS)
def test_detection_stats_count_only_the_owners_house(stack, made, email):
    _, own = OWNERS[email]
    token = token_for(stack, email)
    control = stats(stack, token_for(stack, MAPLE_OWNER), "house").json()
    assert {b["key"]: b["count"] for b in control["data"]}.get(MAPLE, 0) >= 1, control
    for group_by in ("house", "top_label", "day"):
        plain = stats(stack, token, group_by)
        assert plain.status_code == 200, plain.text
        own_only = stats(stack, token, group_by, house_id=own).json()
        assert plain.json() == own_only, (group_by, plain.text, own_only)
        for named in (ACME, SUNRISE):
            assert stats(stack, token, group_by, tenant_id=named).json() == own_only, group_by
        other = stats(stack, token, group_by, house_id=MAPLE).json()
        assert other == {"data": [], "meta": {"total_clips": 0}}, (group_by, other)
    keys = {b["key"] for b in stats(stack, token, "house").json()["data"]}
    assert keys <= {own}, keys
    if email == SUN_OWNER:
        assert keys == {PINE}


@pytest.mark.parametrize("email", OWNERS)
def test_activity_patterns_of_maple_are_empty(stack, made, email):
    _, own = OWNERS[email]
    token = token_for(stack, email)
    control = activity(stack, token_for(stack, MAPLE_OWNER), MAPLE).json()["data"]
    assert control, "Maple's owner sees no activity, so an empty answer would prove nothing"
    for params in ({}, {"room_id": MAPLE_ROOM}):
        r = activity(stack, token, MAPLE, **params)
        assert r.status_code == 200, r.text
        assert r.json()["data"] == [], (params, r.text[:300])
    if email == SUN_OWNER:
        mine = activity(stack, token, own).json()["data"]
        assert mine and {p["house_id"] for p in mine} == {PINE}


# -- staff-only routes --------------------------------------------------------------------------


@pytest.mark.parametrize("email", [*OWNERS, IOT])
def test_cloud_staff_routes_are_403(stack, email):
    token = token_for(stack, email)
    for method, path, body in (
        ("GET", "/api/v1/models", None),
        ("GET", "/api/v1/integrity-reports", None),
        ("POST", "/api/v1/integrity-checks", None),
        ("GET", "/api/v1/data-dictionary", None),
        ("POST", "/api/v1/inference/classify", {"media_id": MISSING}),
        ("POST", f"/api/v1/media-events/{MISSING}/requeue", None),
    ):
        assert_forbidden(stack.request(method, path, token, json=body), f"{email} {method} {path}")


# -- IoT staff: all of their tenant, nothing else -----------------------------------------------

IOT_ENTITIES = [entity for entity in ENTITIES if entity != "alerts"]


def test_iot_staff_lists_show_only_their_tenant(stack, records, made):
    token = token_for(stack, IOT)
    # Every house of Acme as cloud staff see it: the seed has Maple and Oak, and a shared stack may
    # have more (houses added by hand). IoT staff must see all of them and nothing of Sunrise.
    ops_houses, _ = records.page(OPS, token_for(stack, OPS), "houses", tenant_id=ACME)
    acme_houses = {row["house_id"] for row in ops_houses}
    assert {MAPLE, OAK} <= acme_houses and PINE not in acme_houses, acme_houses
    for entity in IOT_ENTITIES:
        key = ENTITIES[entity]
        plain, total = records.page(IOT, token, entity)
        assert {row["house_id"] for row in plain} <= acme_houses, (entity, plain[:3])
        assert {row.get("tenant_id") for row in plain} <= {ACME, None}, (entity, plain[:3])
        assert made["maple"][entity] in {row[key] for row in plain}, entity  # positive half
        rows, named_total = records.page(IOT, token, entity, tenant_id=SUNRISE)
        assert {row["house_id"] for row in rows} <= acme_houses, (entity, rows[:3])
        assert named_total == total, (entity, named_total, total)
        assert records.page(IOT, token, entity, house_id=PINE) == ([], 0), entity


def test_iot_staff_cannot_read_sunrise_alerts_or_stats(stack, records, made):
    token = token_for(stack, IOT)
    sun = token_for(stack, SUN_OWNER)
    for entity in IOT_ENTITIES:
        record_id = made["pine"][entity]
        assert records.get(SUN_OWNER, sun, f"{entity}/{record_id}").status_code == 200, entity
        assert_hidden(records, IOT, token, entity, record_id)
    for path in ("alerts", f"alerts/{made['pine']['alerts']}"):
        assert_forbidden(records.get(IOT, token, path), f"iot records/{path}")
    assert_forbidden(stats(stack, token, "house"), "iot detection stats")
    assert_forbidden(activity(stack, token, PINE), "iot activity patterns")


# -- services -----------------------------------------------------------------------------------


def test_a_service_without_records_read_is_403(stack, records, made):
    token = stack.service_token(NO_RECORDS_CLIENT)
    caller = f"service {NO_RECORDS_CLIENT}"
    for entity, record_id in made["maple"].items():
        for path in (entity, f"{entity}/{record_id}"):
            assert_forbidden(records.get(caller, token, path), f"{caller} records/{path}")
    assert_forbidden(stats(stack, token, "house"), f"{caller} detection stats")
    assert_forbidden(activity(stack, token, MAPLE), f"{caller} activity patterns")


# -- cloud staff --------------------------------------------------------------------------------


def test_cloud_staff_see_both_tenants_unless_narrowed(stack, records, made):
    token = token_for(stack, OPS)
    for entity, key in ENTITIES.items():
        everything, total = records.page(OPS, token, entity)
        listed = {row[key] for row in everything}
        assert {made["maple"][entity], made["pine"][entity]} <= listed, entity
        narrowed, narrowed_total = records.page(OPS, token, entity, tenant_id=SUNRISE)
        assert_only(narrowed, SUNRISE, PINE, entity)
        assert made["pine"][entity] in {row[key] for row in narrowed}, entity
        assert narrowed_total < total, (entity, narrowed_total, total)
    both = {b["key"] for b in stats(stack, token, "house").json()["data"]}
    assert {MAPLE, PINE} <= both, both
    narrowed = stats(stack, token, "house", tenant_id=SUNRISE).json()["data"]
    assert {b["key"] for b in narrowed} == {PINE}, narrowed
