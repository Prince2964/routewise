import argparse
import asyncio
import os
import socket
import sys
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path
from urllib.parse import urlsplit

import psycopg
import pytest
from alembic import command
from alembic.config import Config as AlembicConfig
from fastapi.testclient import TestClient

from app.config import Settings, load_settings
from app.db.bootstrap import BootstrapError, bootstrap, target_from
from app.main import create_app

# Shared API fixtures (env, make_env, people).
pytest_plugins = ["tests.apienv"]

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


ADMIN_URL = os.environ.get(
    "TEST_ADMIN_DATABASE_URL", "postgresql://routewise:routewise@localhost:5432/postgres"
)


@dataclass(frozen=True)
class DbUrls:
    """One test database: `owner` bypasses RLS (migrations, seeding); `app` is the API's role."""

    owner: str
    app: str


def _with_database(url: str, name: str) -> str:
    return url.rsplit("/", 1)[0] + "/" + name


@pytest.fixture(scope="session")
def make_database(live_settings) -> Iterator[Callable[[], DbUrls]]:
    """make_database() -> a new database on the live server, bootstrapped like a real one (roles,
    extensions, grants; `python -m app.cli db-bootstrap`) and dropped at the end of the
    session. Role passwords come from DATABASE_URL / MIGRATION_DATABASE_URL, so the shared,
    server-wide roles keep the passwords the dev setup uses."""
    try:
        target = target_from(live_settings)
    except BootstrapError as exc:
        pytest.fail(f"DATABASE_URL / MIGRATION_DATABASE_URL: {exc}")
    created: list[str] = []

    def make() -> DbUrls:
        name = f"rw_test_{uuid.uuid4().hex[:12]}"
        bootstrap(ADMIN_URL, replace(target, database=name))
        created.append(name)
        return DbUrls(
            owner=_with_database(str(live_settings.migration_database_url), name),
            app=_with_database(str(live_settings.database_url), name),
        )

    yield make
    with psycopg.connect(sync_url(ADMIN_URL), autocommit=True) as conn:
        for name in created:
            conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@pytest.fixture(scope="session")
def migrated_db(make_database) -> DbUrls:
    """A database migrated to head (as the owner), shared by the session."""
    urls = make_database()
    command.upgrade(alembic_config(urls.owner), "head")
    _load_test_pincodes(urls.owner)
    return urls


def _load_test_pincodes(owner_url: str) -> None:
    """The synthetic pincode centroids (tests/fixtures/pincodes_test.csv), as reference data."""
    from app.pincodes import read_canonical

    centroids = read_canonical(Path(__file__).parent / "fixtures" / "pincodes_test.csv")
    with psycopg.connect(sync_url(owner_url)) as conn:
        for c in centroids:
            conn.execute(
                "INSERT INTO pincodes (pincode, district, state, location, offices, source) "
                "VALUES (%s, %s, %s, ST_SetSRID(ST_MakePoint(%s, %s), 4326)::geography, %s, "
                "'test') "
                "ON CONFLICT DO NOTHING",
                (c.pincode, c.district, c.state, c.lng, c.lat, c.places),
            )


@pytest.fixture
def db(migrated_db) -> Iterator[psycopg.Connection]:
    """An owner connection (bypasses RLS) inside a transaction rolled back after the test."""
    with psycopg.connect(sync_url(migrated_db.owner)) as conn:
        try:
            yield conn
        finally:
            conn.rollback()


@pytest.fixture
def app_db(migrated_db) -> Iterator[psycopg.Connection]:
    """A connection as the API's role (row-level security applies), rolled back after the test."""
    with psycopg.connect(sync_url(migrated_db.app)) as conn:
        try:
            yield conn
        finally:
            conn.rollback()
