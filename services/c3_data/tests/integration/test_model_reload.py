"""S-6: a model activation reaches every worker copy and every API copy.

Each copy has its own ``ModelCache``; the active row in ``c3.ml_models`` is what they share.
TensorFlow is never loaded: ``YamnetRunner`` is replaced by a fake that counts loads.
"""

from __future__ import annotations

import os
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from types import SimpleNamespace

import app.ml.model_cache as model_cache_mod
import pytest
from app.api import inference as inference_api
from app.main import create_app
from app.models.orm import MlModel
from app.repositories.ml_model_repo import MlModelRepo
from app.services.model_registry import ModelRegistry
from app.settings import Settings
from app.worker import Worker
from fastapi.testclient import TestClient
from homeai_common import db, mongo
from sqlalchemy import delete, select

pytestmark = pytest.mark.integration

SYSTEM = "00000000-0000-0000-0000-000000000000"
CLASSES = ["Glass", "Dog"]


def _label_map(home_label: str) -> dict:
    return {
        "version": "s6",
        "entries": [
            {
                "home_label": home_label,
                "category": "security",
                "source_classes": ["Glass"],
                "min_confidence": 0.5,
                "rule": "max",
            }
        ],
    }


class _FakeRunner:
    def __init__(self, model_dir: str) -> None:
        self.class_names = CLASSES

    def load(self) -> None:
        pass

    def warm_up(self) -> None:
        pass


@pytest.fixture(autouse=True)
def fake_runner(monkeypatch) -> None:
    monkeypatch.setattr(model_cache_mod, "YamnetRunner", _FakeRunner)


class _Models:
    """v1 active and v2 evaluated, both taken through the registry's state machine."""

    def __init__(self, session) -> None:
        self.session = session
        self.registry = ModelRegistry(MlModelRepo(session), CLASSES)
        suffix = uuid.uuid4().hex[:8]
        self.v1 = self._evaluated(f"a-{suffix}", "glass_break")
        self.v2 = self._evaluated(f"b-{suffix}", "glass_break_v2")
        self.activate(self.v1)

    def _evaluated(self, version: str, home_label: str) -> MlModel:
        model = self.registry.create_version(
            name="yamnet", version=version, created_by=SYSTEM, label_map=_label_map(home_label)
        )
        self.registry.repo.set_metrics(model, {"accuracy": 1.0})
        self.session.commit()
        assert model.status == "evaluated"
        return model

    def activate(self, model: MlModel) -> None:
        self.registry.activate(model.model_id, activated_by=SYSTEM)
        self.session.commit()


@pytest.fixture
def models(pg_session) -> Iterator[_Models]:
    previous = pg_session.scalars(select(MlModel).where(MlModel.status == "active")).one_or_none()
    previous_id = previous.model_id if previous else None
    seeded = _Models(pg_session)
    yield seeded
    pg_session.rollback()
    ids = [seeded.v1.model_id, seeded.v2.model_id]
    pg_session.execute(delete(MlModel).where(MlModel.model_id.in_(ids)))
    if previous_id:
        pg_session.get(MlModel, previous_id).status = "active"
    pg_session.commit()


@pytest.fixture
def make_worker(pg_url) -> Iterator[Callable[..., Worker]]:
    mongo_url = os.environ.get("MONGO_URL_C3")
    if not mongo_url:
        if os.environ.get("CI") == "true":
            pytest.fail("integration store required on CI: MONGO_URL_C3 not set", pytrace=False)
        pytest.skip("MONGO_URL_C3 not set")

    db.configure_db(pg_url)
    workers: list[Worker] = []

    def _make(**overrides) -> Worker:
        settings = Settings(env="test", database_url=pg_url, mongo_url=mongo_url)
        worker = Worker(settings.model_copy(update=overrides))
        # Two copies in one test process would otherwise share the hostname-pid id.
        worker.id = f"s6-{uuid.uuid4().hex}"
        workers.append(worker)
        return worker

    yield _make
    for worker in workers:
        worker.heartbeats.collection.delete_one({"_id": worker.id})
    db.dispose_db()
    mongo.close_mongo()


def _reported_version(worker: Worker) -> str:
    worker.write_heartbeat()
    return worker.heartbeats.collection.find_one({"_id": worker.id})["model_version"]


def _assert_on(workers: list[Worker], model: MlModel) -> None:
    for worker in workers:
        assert worker.cache.model_id == model.model_id
        assert worker.cache.label_map == model.label_map
        assert worker._model["model_id"] == model.model_id
        assert _reported_version(worker) == model.version


def test_activation_reaches_every_worker(models, make_worker):
    workers = [make_worker(), make_worker()]
    for worker in workers:
        worker.reload_model_if_changed()
    _assert_on(workers, models.v1)

    models.activate(models.v2)
    # Nothing is pushed to a worker: it switches when it next checks.
    assert [w.cache.model_id for w in workers] == [models.v1.model_id] * 2

    for worker in workers:
        worker.reload_model_if_changed()
    _assert_on(workers, models.v2)


def test_rollback_returns_every_worker_to_the_old_version(models, make_worker):
    workers = [make_worker(), make_worker()]
    for model in (models.v1, models.v2, models.v1):
        if model.status != "active":
            models.activate(model)
        for worker in workers:
            worker.reload_model_if_changed()
        _assert_on(workers, model)


def test_heartbeat_loop_switches_both_workers_within_four_intervals(models, make_worker):
    interval = 0.5
    workers = [make_worker(worker_heartbeat_interval=interval) for _ in range(2)]
    threads = [threading.Thread(target=w._heartbeat_loop, daemon=True) for w in workers]

    def _all_on(model: MlModel, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if all(w._model and w._model["model_id"] == model.model_id for w in workers):
                return True
            time.sleep(0.02)
        return False

    for thread in threads:
        thread.start()
    try:
        assert _all_on(models.v1, timeout=10)
        models.activate(models.v2)
        assert _all_on(models.v2, timeout=4 * interval)
    finally:
        for worker in workers:
            worker.stop()
        for thread in threads:
            thread.join(timeout=10)
    assert not any(thread.is_alive() for thread in threads)


def test_label_map_only_change_does_not_reload_the_model(models, make_worker, monkeypatch):
    worker = make_worker()
    worker.reload_model_if_changed()
    runner = worker.cache.runner

    reloads: list[bool] = []
    ensure = worker.cache.ensure
    monkeypatch.setattr(
        worker.cache, "ensure", lambda *a, **kw: reloads.append(ensure(*a, **kw)) or reloads[-1]
    )
    # The registry refuses to edit the active model's label map, so change the row directly.
    models.v1.label_map = _label_map("glass_break_edited")
    models.session.commit()
    worker.reload_model_if_changed()

    assert reloads == [False]
    assert worker.cache.runner is runner
    assert worker.cache.label_map == _label_map("glass_break_edited")
    assert worker._model["label_map"] == _label_map("glass_break_edited")


def test_api_copy_b_uses_the_model_activated_on_copy_a(models, pg_url, auth_header, monkeypatch):
    used_labels: list[str] = []

    def _fake_classify(_raw, _runner, _mapper, label_map):
        used_labels.append(label_map["entries"][0]["home_label"])
        return SimpleNamespace(
            top_label="none",
            top_confidence=0.0,
            labels=[],
            raw_top10=[],
            frames=1,
            duration_s=1.0,
            latency_ms=1,
        )

    monkeypatch.setattr(inference_api, "classify_bytes", _fake_classify)
    settings = Settings(env="test", database_url=pg_url, mongo_url=None)
    copy_a, copy_b = create_app(settings), create_app(settings)

    with TestClient(copy_a) as a, TestClient(copy_b) as b:
        headers = auth_header(role="cloud_staff")

        def _classify_on_b() -> str:
            response = b.post(
                "/api/v1/inference/test", files={"file": ("a.wav", b"x")}, headers=headers
            )
            assert response.status_code == 200, response.text
            return response.json()["data"]["model"]["model_id"]

        assert _classify_on_b() == models.v1.model_id
        assert copy_b.state.model_cache.model_id == models.v1.model_id

        activated = a.post(
            f"/api/v1/models/{models.v2.model_id}/activate",
            json={"confirm": True},
            headers=headers,
        )
        assert activated.status_code == 200, activated.text

        assert _classify_on_b() == models.v2.model_id
        assert copy_b.state.model_cache.model_id == models.v2.model_id

    assert used_labels == ["glass_break", "glass_break_v2"]
