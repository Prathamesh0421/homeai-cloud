"""Fixed 64-bit Postgres advisory-lock keys for C3 ("C3" + slot number).

C1 uses 0x4331…, C2 0x4332…, C4 0x4334…, so the keys never collide in the shared database.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import text
from sqlalchemy.engine import Engine

# Slot 0: Alembic. Every copy runs `alembic upgrade head` on start (alembic/env.py, S-3).
MIGRATION_LOCK = 0x4333_0000_0000
# Slots 1-3: scheduled jobs. Stage S-4 uses these to coordinate worker copies.
BASELINE_LOCK = 0x4333_0000_0001
INTEGRITY_LOCK = 0x4333_0000_0002
BACKUP_LOCK = 0x4333_0000_0003


@contextmanager
def advisory_lock(engine: Engine, key: int) -> Iterator[bool]:
    """Yield whether this caller holds the transaction lock for the context block."""
    with engine.connect() as conn, conn.begin():
        yield bool(conn.execute(text("SELECT pg_try_advisory_xact_lock(:k)"), {"k": key}).scalar())
