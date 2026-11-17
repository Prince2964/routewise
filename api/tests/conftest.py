import argparse
import asyncio
import os
import socket
import sys
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from urllib.parse import urlsplit

import psycopg
import pytest
from alembic import command
from alembic.config import Config as AlembicConfig
from fastapi.testclient import TestClient

from app.config import Settings, load_settings
from app.main import create_app

if sys.platform == "win32":
    # Psycopg's async mode can't use the default Proactor loop on Windows.
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


async def ok_check() -> None:
    return None


ALL_OK = {"database": ok_check, "redis": ok_check}


@pytest.fixture
def make_client() -> Iterator[Callable[..., TestClient]]:
    """make_client(settings=None, ready_checks=ALL_OK, raise_server_exceptions=True)."""
    clients: list[TestClient] = []

    def make(
        settings: Settings | None = None,
        ready_checks: dict | None = None,
        raise_server_exceptions: bool = True,
    ) -> TestClient:
        app = create_app(
            settings or load_settings(app_env="test"),
            ready_checks=ALL_OK if ready_checks is None else ready_checks,
        )
        client = TestClient(app, raise_server_exceptions=raise_server_exceptions)
        client.__enter__()  # run lifespan
        clients.append(client)
        return client

    yield make
    for c in clients:
        c.__exit__(None, None, None)


@pytest.fixture
def client(make_client) -> TestClient:
    return make_client()


# ------------------------------------------------------------------ integration


def _reachable(url: str, default_port: int) -> bool:
    parts = urlsplit(url)
    try:
        with socket.create_connection((parts.hostname, parts.port or default_port), timeout=1):
            return True
    except OSError:
        return False


@pytest.fixture(scope="session")
def live_settings() -> Settings:
    """Settings pointing at a real Postgres and Redis (DATABASE_URL / REDIS_URL or the local
    docker-compose defaults). Skips when they aren't reachable, unless REQUIRE_INTEGRATION=1
    (CI), where it fails instead so the tests can't silently stop running."""
    settings = load_settings(app_env="test")
    down = [
        name
        for name, url, port in (
            ("Postgres", str(settings.database_url), 5432),
            ("Redis", str(settings.redis_url), 6379),
        )
        if not _reachable(url, port)
    ]
    if down:
        message = f"{' and '.join(down)} not reachable"
        if os.environ.get("REQUIRE_INTEGRATION") == "1":
            pytest.fail(message)
        pytest.skip(message)
    return settings


# ------------------------------------------------------------------ database (migrations)

API_DIR = Path(__file__).resolve().parents[1]


def sync_url(url: str) -> str:
    """SQLAlchemy URL -> libpq URL for psycopg.connect."""
    return url.replace("postgresql+psycopg://", "postgresql://", 1)


def alembic_config(url: str) -> AlembicConfig:
    cfg = AlembicConfig(str(API_DIR / "alembic.ini"))
    cfg.cmd_opts = argparse.Namespace(x=[f"url={url}"])
    cfg.attributes["configure_logging"] = False
    return cfg


@pytest.fixture(scope="session")
def make_database(live_settings) -> Iterator[Callable[[], str]]:
    """make_database() -> URL of a new, empty database on the live server (dropped at the end
    of the session). Keeps tests away from the dev database."""
    base = str(live_settings.database_url)
    admin_url = sync_url(base).rsplit("/", 1)[0] + "/postgres"
    created: list[str] = []

    def make() -> str:
        name = f"rw_test_{uuid.uuid4().hex[:12]}"
        with psycopg.connect(admin_url, autocommit=True) as conn:
            conn.execute(f'CREATE DATABASE "{name}"')
        created.append(name)
        return base.rsplit("/", 1)[0] + "/" + name

    yield make
    with psycopg.connect(admin_url, autocommit=True) as conn:
        for name in created:
            conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@pytest.fixture(scope="session")
def migrated_db(make_database) -> str:
    """URL of a database migrated to head, shared by the session (tests roll back)."""
    url = make_database()
    command.upgrade(alembic_config(url), "head")
    return url


@pytest.fixture
def db(migrated_db) -> Iterator[psycopg.Connection]:
    """A connection inside a transaction that is rolled back after the test."""
    with psycopg.connect(sync_url(migrated_db)) as conn:
        try:
            yield conn
        finally:
            conn.rollback()
