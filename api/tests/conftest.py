import asyncio
import os
import socket
import sys
from collections.abc import Callable, Iterator
from urllib.parse import urlsplit

import pytest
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
