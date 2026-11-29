"""Deployment status: analysed clips in the last hour come from ``ai_detections.detected_at``."""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from app.services.deployment_status import build_deployment_status
from pymongo import MongoClient

pytestmark = pytest.mark.integration


@pytest.fixture
def mongo_scratch():
    """``db[name]`` maps to a per-test collection, so shared collections are never touched."""
    url = os.environ.get("MONGO_URL_C3")
    if not url:
        if os.environ.get("CI") == "true":
            pytest.fail("integration store required on CI: MONGO_URL_C3 not set", pytrace=False)
        pytest.skip("MONGO_URL_C3 not set")
    client = MongoClient(url, serverSelectionTimeoutMS=2000, tz_aware=True)
    real, suffix = client.get_default_database(), uuid.uuid4().hex[:8]

    class _Db(dict):
        def __missing__(self, name):
            self[name] = real[f"{name}_ds_{suffix}"]
            return self[name]

    db = _Db()
    yield db
    for collection in db.values():
        collection.drop()
    client.close()


def test_counts_detections_from_the_last_hour(mongo_scratch):
    now = datetime.now(UTC)
    inside = [timedelta(seconds=5), timedelta(minutes=30), timedelta(minutes=59)]
    outside = [timedelta(hours=3), timedelta(days=2)]
    mongo_scratch["ai_detections"].insert_many(
        [
            {"_id": str(uuid.uuid4()), "media_id": str(uuid.uuid4()), "detected_at": now - age}
            for age in inside + outside
        ]
    )
    # As the worker leaves a finished clip: analyzed, with claimed_at removed.
    mongo_scratch["media_events"].insert_many(
        [{"_id": str(uuid.uuid4()), "status": "analyzed"} for _ in inside + outside]
    )

    status = build_deployment_status(mongo_scratch, None)

    assert status["queue"]["analyzed_last_hour"] == 3
    assert status["throughput_per_min"] == 0.05
