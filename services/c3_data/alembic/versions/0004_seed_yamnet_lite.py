"""Register ``yamnet-lite 1.0.0`` with the label map of ``yamnet 1.0.0``.

The row is ``registered``, so ``yamnet`` stays the active model until someone evaluates and
activates the lite one.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-08
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NIL_UUID = "00000000-0000-0000-0000-000000000000"
MODEL_ID = "a0000000-0000-4000-8000-000000000002"


def upgrade() -> None:
    op.execute(
        sa.text(
            "INSERT INTO c3.ml_models"
            " (model_id, name, version, source, label_map, status, created_by)"
            " SELECT CAST(:model_id AS uuid), 'yamnet-lite', '1.0.0', 'bundled', label_map,"
            " 'registered', CAST(:created_by AS uuid)"
            " FROM c3.ml_models WHERE name = 'yamnet' AND version = '1.0.0'"
            " ON CONFLICT (name, version) DO NOTHING"
        ).bindparams(model_id=MODEL_ID, created_by=NIL_UUID)
    )


def downgrade() -> None:
    for table in ("model_evaluations", "ml_models"):
        op.execute(
            sa.text(f"DELETE FROM c3.{table} WHERE model_id = CAST(:model_id AS uuid)").bindparams(
                model_id=MODEL_ID
            )
        )
