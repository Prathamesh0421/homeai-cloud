"""S-4: scheduled jobs run once across C3 worker copies."""

from __future__ import annotations

import threading

import pytest
from app.jobs.lock import BACKUP_LOCK, BASELINE_LOCK, INTEGRITY_LOCK
from app.scheduler import _run_locked, run_integrity_job
from homeai_common import db
from sqlalchemy import text

pytestmark = pytest.mark.integration


@pytest.fixture
def configured_db(pg_engine):
    db.configure_db(pg_engine.url.render_as_string(hide_password=False))
    with db.session_scope() as session:
        session.execute(text("DELETE FROM c3.integrity_reports WHERE scope->>'tenant_id' IS NULL"))
    yield
    with db.session_scope() as session:
        session.execute(text("DELETE FROM c3.integrity_reports WHERE scope->>'tenant_id' IS NULL"))
    db.dispose_db()


def test_held_lock_skips_job_then_release_allows_it(pg_engine, configured_db):
    calls: list[str] = []

    with pg_engine.connect() as other_copy:
        other_copy.execute(text("SELECT pg_advisory_lock(:k)"), {"k": BASELINE_LOCK})
        other_copy.commit()
        assert _run_locked("baseline", BASELINE_LOCK, calls.append, "ran") is None
        assert calls == []
        other_copy.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": BASELINE_LOCK})
        other_copy.commit()

    _run_locked("baseline", BASELINE_LOCK, calls.append, "ran")
    assert calls == ["ran"]


def test_two_threads_run_slow_job_once(configured_db):
    started = threading.Event()
    release = threading.Event()
    calls: list[str] = []

    def slow_job() -> None:
        calls.append("ran")
        started.set()
        assert release.wait(timeout=5)

    first = threading.Thread(
        target=_run_locked, args=("baseline", BASELINE_LOCK, slow_job), daemon=True
    )
    first.start()
    assert started.wait(timeout=5)

    second = threading.Thread(
        target=_run_locked, args=("baseline", BASELINE_LOCK, slow_job), daemon=True
    )
    second.start()
    second.join(timeout=5)
    release.set()
    first.join(timeout=5)

    assert not first.is_alive() and not second.is_alive()
    assert calls == ["ran"]


def test_integrity_run_twice_writes_one_report(configured_db, mongo_db, monkeypatch):
    from app.services import integrity_service

    monkeypatch.setattr(integrity_service, "run_checks", lambda _mongo, tenant_id: [])

    _run_locked("integrity", INTEGRITY_LOCK, run_integrity_job, mongo_db)
    _run_locked("integrity", INTEGRITY_LOCK, run_integrity_job, mongo_db)

    with db.session_scope() as session:
        count = session.execute(
            text("SELECT count(*) FROM c3.integrity_reports WHERE scope->>'tenant_id' IS NULL")
        ).scalar_one()
    assert count == 1


def test_raising_job_releases_lock(configured_db):
    def fail() -> None:
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError, match="boom"):
        _run_locked("backup", BACKUP_LOCK, fail)

    calls: list[str] = []
    _run_locked("backup", BACKUP_LOCK, calls.append, "ran")
    assert calls == ["ran"]
