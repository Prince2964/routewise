"""App factory. Run with `uvicorn app.main:app` (from api/)."""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import __version__
from app.api import health
from app.api.v1 import build_router
from app.config import Settings, get_settings
from app.deps import create_resources
from app.errors import install_error_handlers
from app.log import configure_logging, get_logger
from app.middleware import RequestContextMiddleware
from app.schemas import ERROR_RESPONSES

log = get_logger("app")


def create_app(
    settings: Settings | None = None,
    *,
    ready_checks: Mapping[str, health.Check] | None = None,
) -> FastAPI:
    """Build the app. `settings` defaults to the environment (validated here, so bad config
    fails at startup). `ready_checks` replaces the Postgres/Redis checks, for tests."""
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.log_format)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        resources = create_resources(settings)
        app.state.resources = resources
        app.state.ready_checks = (
            dict(ready_checks) if ready_checks is not None else health.default_checks(resources)
        )
        log.info("startup", env=settings.app_env, version=__version__)
        try:
            yield
        finally:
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
