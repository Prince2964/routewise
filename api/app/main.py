"""App factory. Run with `uvicorn app.main:app` (from api/)."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from datetime import datetime

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import __version__
from app.api import health
from app.api.v1 import build_router
from app.auth.deps import utc_now
from app.auth.sms import ConsoleSmsSender, SmsSender, create_sms_sender
from app.build_info import COMMIT
from app.config import Settings, get_settings
from app.deps import create_resources
from app.errors import install_error_handlers
from app.jobs import ArqQueue, InlineQueue, JobQueue
from app.log import configure_logging, get_logger
from app.middleware import RequestContextMiddleware
from app.schemas import ERROR_RESPONSES
from app.storage import PhotoStore, create_photo_store

log = get_logger("app")


def create_app(
    settings: Settings | None = None,
    *,
    ready_checks: Mapping[str, health.Check] | None = None,
    sms_sender: SmsSender | None = None,
    demo_sms_sender: SmsSender | None = None,
    clock: Callable[[], datetime] | None = None,
    job_queue: JobQueue | None = None,
    photo_store: PhotoStore | None = None,
) -> FastAPI:
    """Build the app. `settings` defaults to the environment (validated here, so bad config
    fails at startup). For tests: `ready_checks` replaces the Postgres/Redis checks,
    `sms_sender` the SMS sender (and `demo_sms_sender` the one demo orgs use: always the console
    sender otherwise), `clock` the current time used by auth, and `job_queue` the
    background job queue (an `InlineQueue` runs jobs in-process), and `photo_store` the object
    store for delivery photos (`FakePhotoStore`)."""
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.log_format)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        resources = create_resources(settings)
        app.state.resources = resources
        queue = job_queue or ArqQueue(settings)
        if isinstance(queue, InlineQueue):
            queue.bind(
                resources, settings, sms_sender=app.state.sms_sender,
                demo_sms_sender=app.state.demo_sms_sender, photo_store=app.state.photo_store,
            )  # fmt: skip
        app.state.jobs = queue
        app.state.ready_checks = (
            dict(ready_checks)
            if ready_checks is not None
            else health.default_checks(resources, strict_role=settings.app_env == "prod")
        )
        log.info("startup", env=settings.app_env, version=__version__, commit=COMMIT)
        try:
            yield
        finally:
            await queue.aclose()
            await resources.aclose()
            log.info("shutdown")

    docs = settings.docs_enabled
    app = FastAPI(
        title="RouteWise API",
        version=__version__,
        description="Route optimization and fleet management for India.",
        lifespan=lifespan,
        docs_url="/docs" if docs else None,
        redoc_url="/redoc" if docs else None,
        openapi_url="/openapi.json" if docs else None,
        responses=ERROR_RESPONSES,
    )
    app.state.settings = settings
    app.state.sms_sender = sms_sender or create_sms_sender(settings)
    # Demo orgs (invented phone numbers) never get real SMS, whatever SMS_SENDER is.
    app.state.demo_sms_sender = demo_sms_sender or ConsoleSmsSender()
    app.state.clock = clock or utc_now
    app.state.photo_store = photo_store or create_photo_store(settings)

    install_error_handlers(app)
    app.include_router(health.router)
    app.include_router(build_router())

    # Added last = outermost: the request ID is set before anything else runs.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["x-request-id"],
    )
    app.add_middleware(RequestContextMiddleware)
    return app


app = create_app()
