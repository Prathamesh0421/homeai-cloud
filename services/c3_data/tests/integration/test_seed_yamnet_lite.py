"""Migration 0004 registers yamnet-lite next to the active yamnet model."""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text

SERVICE_DIR = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.integration

LITE = "name = 'yamnet-lite' AND version = '1.0.0'"


@pytest.fixture
def alembic_cfg(pg_engine, monkeypatch):
    """Alembic on a fresh c3 schema at 0003; left at head afterwards."""
    monkeypatch.setenv("DATABASE_URL_C3", pg_engine.url.render_as_string(hide_password=False))
    cfg = Config()  # no ini file, so the test's logging config is left alone
    cfg.set_main_option("script_location", str(SERVICE_DIR / "alembic"))
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "0003")
    yield cfg
    command.upgrade(cfg, "head")


def _rows(pg_engine, sql: str) -> list:
    with pg_engine.connect() as conn:
        return conn.execute(text(sql)).all()


def test_upgrade_adds_a_registered_lite_model_and_yamnet_stays_active(pg_engine, alembic_cfg):
    command.upgrade(alembic_cfg, "head")

    [lite] = _rows(pg_engine, f"SELECT status, source, label_map FROM c3.ml_models WHERE {LITE}")
    [active] = _rows(
        pg_engine, "SELECT name, version, label_map FROM c3.ml_models WHERE status = 'active'"
    )
    assert (lite.status, lite.source) == ("registered", "bundled")
    assert (active.name, active.version) == ("yamnet", "1.0.0")
    assert lite.label_map == active.label_map


def test_upgrade_again_changes_nothing(pg_engine, alembic_cfg):
    command.upgrade(alembic_cfg, "head")
    before = _rows(pg_engine, "SELECT * FROM c3.ml_models ORDER BY name")
    command.upgrade(alembic_cfg, "head")
    # Run 0004 itself a second time, with its row already there.
    command.stamp(alembic_cfg, "0003")
    command.upgrade(alembic_cfg, "head")

    assert _rows(pg_engine, "SELECT * FROM c3.ml_models ORDER BY name") == before


def test_downgrade_removes_the_lite_model_and_its_evaluations(pg_engine, alembic_cfg):
    command.upgrade(alembic_cfg, "head")
    with pg_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO c3.model_evaluations"
                " (evaluation_id, model_id, dataset, metrics, started_at, finished_at, created_by)"
                " SELECT gen_random_uuid(), model_id, 'eval-v1', '{}', now(), now(), created_by"
                f" FROM c3.ml_models WHERE {LITE}"
            )
        )

    command.downgrade(alembic_cfg, "0003")

    assert _rows(pg_engine, "SELECT name FROM c3.ml_models") == [("yamnet",)]
    assert _rows(pg_engine, "SELECT 1 FROM c3.model_evaluations") == []
