"""C3 background jobs coordinated across every worker copy (C3-12, Rev4 §5).

Each worker process has an APScheduler ``BackgroundScheduler`` that drives all three nightly
jobs: the activity baseline, the integrity check across all tenants, and the backup to S3.
Postgres transaction advisory locks ensure only one worker runs each job at a time.

Baseline ``$set``s computed values and backup writes date-keyed S3 objects, so both are
idempotent. Integrity skips when an all-tenant report started in the last ten minutes, so a
second worker firing just after the first finishes does not write a duplicate result.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from apscheduler.schedulers.background import BackgroundScheduler
from homeai_common import db, mongo
from sqlalchemy import select

from app.jobs.backup import run_backup_job
from app.jobs.lock import BACKUP_LOCK, BASELINE_LOCK, INTEGRITY_LOCK, advisory_lock
from app.models.orm import IntegrityReport
from app.repositories.integrity_repo import CheckAlreadyRunning, IntegrityRepo
from app.services import integrity_service
from app.services.activity_service import run_baseline_job
from app.settings import Settings

logger = logging.getLogger("c3.scheduler")
INTEGRITY_RECENT_WINDOW = timedelta(minutes=10)


def _integrity_ran_recently() -> bool:
    cutoff = datetime.now(UTC) - INTEGRITY_RECENT_WINDOW
    with db.session_scope() as session:
        stmt = (
            select(IntegrityReport.report_id)
            .where(IntegrityReport.scope["tenant_id"].astext.is_(None))
            .where(IntegrityReport.started_at >= cutoff)
            .limit(1)
        )
        return session.execute(stmt).first() is not None


def _run_locked(name: str, key: int, fn: Callable[..., Any], *args: Any) -> Any:
    """Run one scheduled job while this process owns its cross-worker Postgres lock."""
    with advisory_lock(db.get_engine(), key) as held:
        if not held:
            logger.info("%s skipped: another copy is running it", name)
            return None
        if key == INTEGRITY_LOCK and _integrity_ran_recently():
            logger.info("%s skipped: an all-tenant report started recently", name)
            return None
        return fn(*args)


def run_integrity_job(mongo_db) -> int:
    """Nightly all-tenant integrity scan; record one report row. Returns findings count.

    Uses its own write session (c3_app) for the report row. ``CheckAlreadyRunning`` means an
    operator-triggered all-tenant check is in flight, so the nightly run yields and logs.
    """
    with db.session_scope() as session:  # commit on success, rollback on error
        repo = IntegrityRepo(session)
        try:
            report_id = repo.start({"tenant_id": None}, requested_by=None)
        except CheckAlreadyRunning:
            logger.info("integrity job skipped: a check is already running")
            return 0
        session.commit()  # make the running row visible before the (slow) scan

        try:
            findings = integrity_service.run_checks(mongo_db, tenant_id=None)
            repo.finish(report_id, findings)
        except Exception:
            repo.fail(report_id)
            raise
        logger.info("integrity job done", extra={"findings": len(findings)})
        return len(findings)


def build_scheduler(settings: Settings, mongo_db) -> BackgroundScheduler:
    """Create (but do not start) the scheduler with both nightly jobs registered."""
    scheduler = BackgroundScheduler(timezone="UTC")

    scheduler.add_job(
        _run_locked,
        trigger="cron",
        hour=settings.baseline_job_hour,
        minute=0,
        args=["baseline", BASELINE_LOCK, run_baseline_job, mongo_db],
        id="baseline",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        _run_locked,
        trigger="cron",
        hour=settings.integrity_job_hour,
        minute=0,
        args=["integrity", INTEGRITY_LOCK, run_integrity_job, mongo_db],
        id="integrity",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    # Nightly backup to S3 (C3-14). Takes settings (s3 bucket, db + mongo URIs); it shells out to
    # pg_dump/mongodump with the URI directly. Only registered when S3 looks configured.
    scheduler.add_job(
        _run_locked,
        trigger="cron",
        hour=settings.backup_job_hour,
        minute=0,
        args=["backup", BACKUP_LOCK, run_backup_job, settings],
        id="backup",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    return scheduler


def start_scheduler(settings: Settings) -> BackgroundScheduler | None:
    """Build and start the scheduler for a worker, or None if disabled/unconfigured.

    Returns the running scheduler so the caller can shut it down on stop.
    """
    if not settings.scheduler_enabled:
        logger.info("scheduler disabled (C3_SCHEDULER_ENABLED=false)")
        return None
    if not settings.mongo_url:
        logger.warning("scheduler not started: MONGO_URL_C3 unset")
        return None

    mongo_db = mongo.get_mongo_db(settings.mongo_url)
    scheduler = build_scheduler(settings, mongo_db)
    scheduler.start()
    logger.info(
        "scheduler started",
        extra={
            "baseline_hour": settings.baseline_job_hour,
            "integrity_hour": settings.integrity_job_hour,
            "backup_hour": settings.backup_job_hour,
        },
    )
    return scheduler
