"""S-7: the queued-clip backlog metric. Real Mongo (throwaway collections), no AWS."""

from __future__ import annotations

import logging
import os
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta

import boto3
import pytest
from app.main import create_app
from app.services.backlog_metric import THREAD_NAME, BacklogPublisher, count_backlog
from app.settings import Settings
from botocore.stub import Stubber
from fastapi.testclient import TestClient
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


# -- wired into the API (the app's lifespan starts and stops the publisher) --------------------


@pytest.fixture
def app_settings(pg_url, scratch):
    """Settings for a real app. ``scratch`` is used only for its Mongo-or-skip check."""
    return Settings(
        env="test",
        database_url=pg_url,
        mongo_url=os.environ["MONGO_URL_C3"],
        backlog_metric_enabled=True,
        backlog_metric_interval=1,
    )


def _app(settings: Settings, client: _Client):
    app = create_app(settings)
    app.state.cloudwatch_client_factory = lambda: client
    return app


def _threads() -> list[threading.Thread]:
    return [t for t in threading.enumerate() if t.name == THREAD_NAME]


def _wait_for(condition, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.05)
    return condition()


def test_app_with_the_flag_off_starts_no_publisher(app_settings):
    assert Settings(env="test").backlog_metric_enabled is False
    off = app_settings.model_copy(update={"backlog_metric_enabled": False})
    client = _Client()
    with TestClient(_app(off, client)):
        assert _threads() == []
        time.sleep(1.2)
    assert client.calls == []


def test_app_publishes_and_stops_the_thread_on_shutdown(app_settings):
    client = _Client()
    with TestClient(_app(app_settings, client)):
        [thread] = _threads()
        assert _wait_for(lambda: client.calls)
        stopping = time.monotonic()
    assert time.monotonic() - stopping < 5
    assert not thread.is_alive()


def test_app_stays_healthy_when_cloudwatch_fails(app_settings):
    client = _Client(failures=1000)
    with TestClient(_app(app_settings, client)) as http:
        assert _wait_for(lambda: client.failures < 1000)
        assert http.get("/api/v1/health/c3").status_code == 200
        assert _threads()


def test_two_app_copies_publish_the_same_values_independently(app_settings):
    clients = _Client(), _Client()
    events = MongoClient(app_settings.mongo_url).get_default_database()["media_events"]
    seeded = [{"_id": f"s7-{uuid.uuid4()}", "status": "queued"} for _ in range(3)]
    events.insert_many(seeded)
    try:
        with TestClient(_app(app_settings, clients[1])):
            with TestClient(_app(app_settings, clients[0])):
                assert _wait_for(lambda: all(c.calls for c in clients))
                first, second = (_values(c.calls[-1]) for c in clients)
                assert first == second
                assert first["QueuedClips"] >= len(seeded)
            before = len(clients[1].calls)
            # One copy has shut down; the other keeps publishing.
            assert _wait_for(lambda: len(clients[1].calls) >= before + 2)
    finally:
        events.delete_many({"_id": {"$in": [d["_id"] for d in seeded]}})
        events.database.client.close()
