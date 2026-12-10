"""C1 house location: ``latitude`` / ``longitude`` on ``c1.houses`` for the house map.

Both are nullable (existing houses have no pin) and must be set or cleared together. Readers keep
their 0001 grants: column additions are covered by the table-level ``SELECT``.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-09
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "c1"


def upgrade() -> None:
    op.add_column("houses", sa.Column("latitude", sa.Float()), schema=SCHEMA)
    op.add_column("houses", sa.Column("longitude", sa.Float()), schema=SCHEMA)
    op.create_check_constraint(
        "ck_houses_latitude", "houses", "latitude BETWEEN -90 AND 90", schema=SCHEMA
    )
    op.create_check_constraint(
        "ck_houses_longitude", "houses", "longitude BETWEEN -180 AND 180", schema=SCHEMA
    )
    op.create_check_constraint(
        "ck_houses_location_pair",
        "houses",
        "(latitude IS NULL) = (longitude IS NULL)",
        schema=SCHEMA,
    )


def downgrade() -> None:
    for name in ("ck_houses_location_pair", "ck_houses_longitude", "ck_houses_latitude"):
        op.drop_constraint(name, "houses", type_="check", schema=SCHEMA)
    op.drop_column("houses", "longitude", schema=SCHEMA)
    op.drop_column("houses", "latitude", schema=SCHEMA)
