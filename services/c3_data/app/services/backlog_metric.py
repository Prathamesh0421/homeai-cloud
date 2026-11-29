"""Queued-clip backlog metric for the worker Auto Scaling group (S-7, docs/08 A-7).

Runs in the API, not the worker, because the worker group can be at zero machines. Every API
copy publishes (no lock or leader): copies sharing a database send the same values, so the
scaling rule must use the Average statistic, never Sum.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import boto3
from botocore.config import Config
from pymongo.database import Database

from app.repositories.heartbeat_repo import COLLECTION as HB_COLLECTION
from app.repositories.media_event_repo import COLLECTION as EV_COLLECTION
from app.settings import Settings

logger = logging.getLogger("c3.backlog_metric")

THREAD_NAME = "c3-backlog-metric"
LIVE_HEARTBEAT_INTERVALS = 3  # a worker is active if it beat within this many intervals


def count_backlog(
    mongo_db: Database, heartbeat_interval: float, now: datetime | None = None
) -> dict[str, float]:
    """The three metric values. ``BacklogPerWorker`` divides by at least 1, so a backlog still
    shows with no worker running (which is what allows scaling up from zero)."""
    now = now or datetime.now(UTC)
    fresh_since = now - timedelta(seconds=LIVE_HEARTBEAT_INTERVALS * heartbeat_interval)
    queued = mongo_db[EV_COLLECTION].count_documents({"status": "queued"})
    workers = mongo_db[HB_COLLECTION].count_documents({"last_heartbeat": {"$gt": fresh_since}})
    return {
        "QueuedClips": queued,
        "ActiveWorkers": workers,
        "BacklogPerWorker": queued / max(1, workers),
    }


def _cloudwatch_client(settings: Settings) -> Any:
    # Short timeouts: an unreachable endpoint must not hold the thread for long.
    return boto3.client(
        "cloudwatch",
        region_name=settings.aws_region,
        endpoint_url=settings.aws_endpoint,
        config=Config(connect_timeout=3, read_timeout=5, retries={"total_max_attempts": 2}),
    )


class BacklogPublisher:
    """Publishes ``count_backlog`` on a daemon thread until ``stop()``."""

    def __init__(
        self,
        settings: Settings,
        mongo_db: Database,
        client_factory: Callable[[], Any] | None = None,
    ) -> None:
        self.mongo_db = mongo_db
        self.namespace = settings.backlog_metric_namespace
        self.interval = settings.backlog_metric_interval
        self.heartbeat_interval = settings.worker_heartbeat_interval
        self._client_factory = client_factory or (lambda: _cloudwatch_client(settings))
        self._client: Any = None  # created on the first publish, never at startup
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def publish_once(self) -> bool:
        """Count and send once. Returns False on any failure and never raises."""
        try:
            values = count_backlog(self.mongo_db, self.heartbeat_interval)
            if self._client is None:
                self._client = self._client_factory()
            self._client.put_metric_data(
                Namespace=self.namespace,
                MetricData=[
                    {"MetricName": name, "Value": float(value), "Unit": "Count"}
                    for name, value in values.items()
                ],
            )
        except Exception as exc:
            # One line without a traceback: the next interval tries again.
            logger.warning(
                "backlog metric publish failed",
                extra={"error": f"{type(exc).__name__}: {exc}"[:200]},
            )
            return False
        return True

    def start(self) -> None:
        """Publish every interval, the first time one interval from now."""
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name=THREAD_NAME, daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            self.publish_once()
