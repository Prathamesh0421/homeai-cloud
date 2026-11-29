"""C3 FastAPI app factory. Mirrors C2's create_app pattern."""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager

from fastapi import FastAPI
from homeai_common import db, mongo
from homeai_common.auth import configure_jwks
from homeai_common.errors import install_error_handlers
from homeai_common.health import HealthCheck, health_router
from homeai_common.logging import RequestIdMiddleware, configure_logging

from app.api import (
    activity,
    detections,
    dictionary,
    inference,
    integrity,
    media_events,
    models,
    records,
)
from app.db.mongo_indexes import ensure_indexes
from app.ml.model_cache import ModelCache
from app.services.backlog_metric import BacklogPublisher
from app.services.model_registry import bundled_class_names
from app.services.rate_limit import PostgresRateLimiter
from app.settings import SERVICE_NAME, Settings, get_settings

RECORDS_RATE_LIMIT_PER_MIN = 60


class _CurrentMongo:
    """Looks the database up on each use, as requests and health checks do, so a long-lived
    thread never holds a client that has been closed, and building it opens no connection."""

    def __init__(self, url: str) -> None:
        self._url = url

    def __getitem__(self, name: str):
        return mongo.get_mongo_db(self._url)[name]


def default_checks(settings: Settings) -> dict[str, HealthCheck]:
    """Postgres (own c3_app role) and the Mongo C3 reads/writes (detections)."""
    checks: dict[str, HealthCheck] = {"db": db.check_database}
    if settings.mongo_url:
        url = settings.mongo_url
        checks["mongo"] = lambda: mongo.check_mongo(mongo.get_mongo_db(url))
    return checks


def create_app(
    settings: Settings | None = None, checks: Mapping[str, HealthCheck] | None = None
) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(SERVICE_NAME, settings.log_level)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        # Engines, Mongo clients and JWKS fetches are lazy: startup never needs the network.
        if settings.database_url:
            db.configure_db(settings.database_url, reader_url=settings.database_reader_url)
        if settings.mongo_url:
            # Idempotent; creates C3-owned indexes (ai_detections, activity_patterns,
            # worker_heartbeats TTL). Tolerate Mongo being unreachable at startup so the
            # API can still serve health/docs and report a degraded Mongo check.
            with contextlib.suppress(Exception):
                ensure_indexes(mongo.get_mongo_db(settings.mongo_url))
        configure_jwks(settings.jwks_url)
        publisher = None
        if settings.backlog_metric_enabled and settings.mongo_url:
            publisher = BacklogPublisher(
                settings,
                _CurrentMongo(settings.mongo_url),
                client_factory=app.state.cloudwatch_client_factory,
            )
            publisher.start()
        yield
        if publisher is not None:
            publisher.stop()
        db.dispose_db()
        mongo.close_mongo()

    app = FastAPI(
        title="HomeAI Cloud — C3 System Database Management and AI inference",
        version="0.1.0",
        docs_url="/api/v1/docs/c3",
        redoc_url=None,
        openapi_url="/api/v1/docs/c3/openapi.json",
        swagger_ui_parameters={"persistAuthorization": True},
        lifespan=lifespan,
    )
    app.state.settings = settings
    # None = the real CloudWatch client; tests set a fake before the app starts.
    app.state.cloudwatch_client_factory = None
    # Process-level YAMNet + label-map cache; the TF model loads lazily on first use.
    app.state.model_cache = ModelCache(settings.model_dir)
    # YAMNet class names for the label-map editor / validation; read from the bundled CSV
    # (no TF load). Empty when the model is not bundled (e.g. unit tests), overridable in tests.
    with contextlib.suppress(Exception):
        app.state.class_names = bundled_class_names(settings.model_dir)
    if not getattr(app.state, "class_names", None):
        app.state.class_names = []
    # Per-user limiter for the Records API (> 60/min/user -> 429).
    app.state.records_limiter = PostgresRateLimiter(
        "records", limit=RECORDS_RATE_LIMIT_PER_MIN, window_s=60
    )
    install_error_handlers(app)
    app.add_middleware(RequestIdMiddleware)

    app.include_router(
        health_router(
            "c3",
            checks if checks is not None else default_checks(settings),
            version=settings.git_sha,
        )
    )
    app.include_router(inference.router)
    app.include_router(models.router)
    app.include_router(media_events.router)
    app.include_router(records.router)
    app.include_router(detections.router)
    app.include_router(activity.router)
    app.include_router(integrity.router)
    app.include_router(dictionary.router)
    return app
