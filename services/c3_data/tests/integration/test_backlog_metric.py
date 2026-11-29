"""S-7: the queued-clip backlog metric. Real Mongo (throwaway collections), no AWS."""

from __future__ import annotations

import logging
import os
import time
import uuid
from datetime import UTC, datetime, timedelta

import boto3
import pytest
from app.services.backlog_metric import BacklogPublisher, count_backlog
from app.settings import Settings
from botocore.stub import Stubber
from pymongo import MongoClient

pytestmark = pytest.mark.integration


class _ScratchDb:
    """``db[name]`` maps to a per-test collection, so shared collections are never touched."""

    def __init__(self, db) -> None:
        self._db = db
        self._suffix = uuid.uuid4().hex[:8]
        self.used: set[str] = set()

    def __getitem__(self, name: str):
        full = f"{name}_bm_{self._suffix}"
        self.used.add(full)
        return self._db[full]

    def drop(self) -> None:
        for name in self.used:
            self._db[name].drop()


@pytest.fixture
def scratch():
    url = os.environ.get("MONGO_URL_C3")
    if not url:
        if os.environ.get("CI") == "true":
            pytest.fail("integration store required on CI: MONGO_URL_C3 not set", pytrace=False)
        pytest.skip("MONGO_URL_C3 not set")
    client = MongoClient(url, serverSelectionTimeoutMS=2000, tz_aware=True)
    db = _ScratchDb(client.get_default_database())
    yield db
    db.drop()
    client.close()


class _Client:
    def __init__(self, failures: int = 0) -> None:
        self.calls: list[dict] = []
        self.failures = failures

    def put_metric_data(self, **kwargs) -> None:
        if self.failures:
            self.failures -= 1
            raise RuntimeError("cloudwatch down")
        self.calls.append(kwargs)


def _publisher(db, client, **overrides) -> BacklogPublisher:
    settings = Settings(env="test").model_copy(update=overrides)
    return BacklogPublisher(settings, db, client_factory=lambda: client)


def _seed(db, statuses: dict[str, int], heartbeat_ages: list[int], now: datetime) -> None:
    clips = [{"_id": str(uuid.uuid4()), "status": s} for s, n in statuses.items() for _ in range(n)]
    if clips:
        db["media_events"].insert_many(clips)
    for age in heartbeat_ages:
        db["worker_heartbeats"].insert_one(
            {"_id": str(uuid.uuid4()), "last_heartbeat": now - timedelta(seconds=age)}
        )


def _values(call: dict) -> dict[str, float]:
    return {m["MetricName"]: m["Value"] for m in call["MetricData"]}


def test_counts_queued_clips_and_fresh_workers(scratch):
    now = datetime.now(UTC)
    _seed(scratch, {"queued": 3, "processing": 2, "analyzed": 1, "failed": 1}, [1, 25, 31], now)
    assert count_backlog(scratch, 10, now=now) == {
        "QueuedClips": 3,
        "ActiveWorkers": 2,
        "BacklogPerWorker": 1.5,
    }


def test_no_workers_divides_by_one(scratch):
    _seed(scratch, {"queued": 4}, [], datetime.now(UTC))
    assert count_backlog(scratch, 10) == {
        "QueuedClips": 4,
        "ActiveWorkers": 0,
        "BacklogPerWorker": 4,
    }


def test_empty_queue_is_all_zeros(scratch):
    assert set(count_backlog(scratch, 10).values()) == {0}


def test_publish_sends_one_call_without_dimensions(scratch):
    _seed(scratch, {"queued": 3}, [1, 1], datetime.now(UTC))
    client = boto3.client(
        "cloudwatch", region_name="us-west-2", aws_access_key_id="t", aws_secret_access_key="t"
    )
    expected = {"QueuedClips": 3.0, "ActiveWorkers": 2.0, "BacklogPerWorker": 1.5}
    with Stubber(client) as stub:
        # Stubber compares the parameters exactly, so an added Dimensions key would fail.
        stub.add_response(
            "put_metric_data",
            {},
            {
                "Namespace": "HomeAI/C3",
                "MetricData": [
                    {"MetricName": n, "Value": v, "Unit": "Count"} for n, v in expected.items()
                ],
            },
        )
        assert _publisher(scratch, client).publish_once() is True
        stub.assert_no_pending_responses()


def test_client_error_returns_false_and_warns(scratch, caplog):
    publisher = _publisher(scratch, _Client(failures=1))
    with caplog.at_level(logging.WARNING, logger="c3.backlog_metric"):
        assert publisher.publish_once() is False
    [record] = [r for r in caplog.records if r.name == "c3.backlog_metric"]
    assert record.levelno == logging.WARNING
    assert record.exc_info is None
    assert "cloudwatch down" in record.error


def test_unreachable_mongo_returns_false_and_sends_nothing():
    mongo = MongoClient("mongodb://127.0.0.1:1/x", serverSelectionTimeoutMS=200)
    client = _Client()
    try:
        assert _publisher(mongo["x"], client).publish_once() is False
    finally:
        mongo.close()
    assert client.calls == []


def test_stop_returns_quickly_and_client_is_not_created_at_start(scratch):
    created: list[int] = []
    settings = Settings(env="test", backlog_metric_interval=3600)
    publisher = BacklogPublisher(settings, scratch, client_factory=lambda: created.append(1))
    publisher.start()
    started = time.monotonic()
    publisher.stop()
    assert time.monotonic() - started < 2
    assert not publisher._thread.is_alive()
    assert created == []


def test_thread_keeps_publishing_after_a_failure(scratch):
    client = _Client(failures=1)
    publisher = _publisher(scratch, client, backlog_metric_interval=0.05)
    publisher.start()
    try:
        deadline = time.monotonic() + 5
        while len(client.calls) < 2 and time.monotonic() < deadline:
            time.sleep(0.02)
    finally:
        publisher.stop()
    assert len(client.calls) >= 2


def test_two_copies_each_publish_the_same_values(scratch):
    _seed(scratch, {"queued": 5}, [1], datetime.now(UTC))
    broken, first, second = _Client(failures=1), _Client(), _Client()
    assert _publisher(scratch, broken).publish_once() is False
    assert _publisher(scratch, first).publish_once() is True
    assert _publisher(scratch, second).publish_once() is True
    assert len(first.calls) == len(second.calls) == 1
    assert _values(first.calls[0]) == _values(second.calls[0])
    assert _values(first.calls[0])["QueuedClips"] == 5
