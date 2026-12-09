"""S-5: the Records API rate limit counts in Postgres across C3 copies."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from app.services.rate_limit import PostgresRateLimiter
from sqlalchemy import create_engine, text

pytestmark = pytest.mark.integration
SERVICE_DIR = Path(__file__).resolve().parents[2]


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


@pytest.fixture
def rate_bucket(pg_session):
    bucket = f"test-{uuid.uuid4().hex[:20]}"
    yield bucket
    pg_session.execute(text("DELETE FROM c3.rate_limit_hits WHERE bucket = :b"), {"b": bucket})
    pg_session.commit()


def _rows(session, bucket):
    return session.execute(
        text("SELECT key, hits FROM c3.rate_limit_hits WHERE bucket = :b ORDER BY key"),
        {"b": bucket},
    ).all()


def test_allows_the_limit_then_blocks_until_next_window(pg_session, rate_bucket):
    limiter = PostgresRateLimiter(rate_bucket, limit=3, window_s=60)
    assert [limiter.hit(pg_session, "user") for _ in range(3)] == [0, 0, 0]
    retry_after = limiter.hit(pg_session, "user")
    assert 1 <= retry_after <= 60
    assert _rows(pg_session, rate_bucket) == [("user", 4)]


def test_copies_share_one_count(pg_session, rate_bucket):
    first = PostgresRateLimiter(rate_bucket, limit=2, window_s=60)
    second = PostgresRateLimiter(rate_bucket, limit=2, window_s=60)
    assert first.hit(pg_session, "user") == 0
    assert second.hit(pg_session, "user") == 0
    assert first.hit(pg_session, "user") > 0
    assert second.hit(pg_session, "user") > 0


def test_keys_and_buckets_are_independent(pg_session, rate_bucket):
    other_bucket = f"other-{uuid.uuid4().hex[:20]}"
    try:
        limiter = PostgresRateLimiter(rate_bucket, limit=1, window_s=60)
        other = PostgresRateLimiter(other_bucket, limit=1, window_s=60)
        assert limiter.hit(pg_session, "a") == 0
        assert limiter.hit(pg_session, "a") > 0
        assert limiter.hit(pg_session, "b") == 0
        assert other.hit(pg_session, "a") == 0
    finally:
        pg_session.execute(
            text("DELETE FROM c3.rate_limit_hits WHERE bucket = :b"), {"b": other_bucket}
        )
        pg_session.commit()


def test_new_window_starts_from_zero(pg_session, rate_bucket):
    pg_session.execute(
        text(
            "INSERT INTO c3.rate_limit_hits VALUES "
            "(:b, 'a', to_timestamp(floor(extract(epoch FROM now()) / 60) * 60) "
            "- interval '60 seconds', 99)"
        ),
        {"b": rate_bucket},
    )
    assert PostgresRateLimiter(rate_bucket, limit=1, window_s=60).hit(pg_session, "a") == 0


def test_past_windows_are_swept_once_per_window(pg_session, rate_bucket):
    other_bucket = f"other-{uuid.uuid4().hex[:20]}"
    old = datetime.now(UTC) - timedelta(minutes=10)
    pg_session.execute(
        text("INSERT INTO c3.rate_limit_hits VALUES (:b, 'old', :w, 5), (:other, 'old', :w, 5)"),
        {"b": rate_bucket, "other": other_bucket, "w": old},
    )
    try:
        clock = Clock()
        limiter = PostgresRateLimiter(rate_bucket, limit=5, window_s=60, clock=clock)
        limiter.hit(pg_session, "new")
        assert [key for key, _ in _rows(pg_session, rate_bucket)] == ["new", "old"]
        clock.t += 60
        limiter.hit(pg_session, "new")
        assert _rows(pg_session, rate_bucket) == [("new", 2)]
        assert _rows(pg_session, other_bucket) == [("old", 5)]
    finally:
        pg_session.execute(
            text("DELETE FROM c3.rate_limit_hits WHERE bucket = :b"), {"b": other_bucket}
        )
        pg_session.commit()


def test_long_keys_are_truncated(pg_session, rate_bucket):
    PostgresRateLimiter(rate_bucket, limit=1, window_s=60).hit(pg_session, "x" * 100)
    assert _rows(pg_session, rate_bucket) == [("x" * 64, 1)]


def test_migration_round_trip_on_scratch_database(pg_engine, monkeypatch):
    if pg_engine.url.username != "postgres":
        pytest.skip("scratch database creation requires the integration admin role")

    name = f"c3_rate_{uuid.uuid4().hex}"
    admin_url = pg_engine.url.set(database="postgres")
    admin = create_engine(admin_url, isolation_level="AUTOCOMMIT", future=True)
    with admin.connect() as conn:
        conn.exec_driver_sql(f'CREATE DATABASE "{name}"')

    scratch_url = pg_engine.url.set(database=name)
    monkeypatch.setenv("DATABASE_URL_C3", scratch_url.render_as_string(hide_password=False))
    cfg = Config()
    cfg.set_main_option("script_location", str(SERVICE_DIR / "alembic"))
    try:
        command.upgrade(cfg, "head")
        command.downgrade(cfg, "0002")  # below 0003, which creates the table
        scratch = create_engine(scratch_url, future=True)
        try:
            with scratch.connect() as conn:
                assert (
                    conn.execute(text("SELECT to_regclass('c3.rate_limit_hits')")).scalar() is None
                )
        finally:
            scratch.dispose()
        command.upgrade(cfg, "head")
    finally:
        with admin.connect() as conn:
            conn.execute(
                text("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = :d"),
                {"d": name},
            )
            conn.exec_driver_sql(f'DROP DATABASE IF EXISTS "{name}"')
        admin.dispose()
