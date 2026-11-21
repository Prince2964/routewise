"""Shared resources (database engine, Redis client) and the FastAPI dependencies that use them.

The engine and Redis client are created when the app starts and closed when it stops (see
`lifespan` in app.main). Neither connects until first used, so the app starts even if
Postgres or Redis is down; GET /ready reports that.

`get_session` gives each request one AsyncSession inside one transaction: committed if the
endpoint returns, rolled back if it raises. It sets no org, so row-level security (#9) shows it
no tenant rows: only the auth endpoints use it, through the pre-org lookup functions.
Everything else uses `TenantSession` (app.auth.deps), which calls `set_org` first.

Both are declared with `transaction()`, so the commit finishes before the response is sent
(#57): a client's next request sees the write, and a failed commit is a 500, not a 200.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import Depends, Request
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.config import Settings


@dataclass
class Resources:
    engine: AsyncEngine
    sessions: async_sessionmaker[AsyncSession]
    redis: Redis

    async def aclose(self) -> None:
        await self.redis.aclose()
        await self.engine.dispose()


def create_resources(settings: Settings) -> Resources:
    engine = create_async_engine(
        str(settings.database_url),
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=10,
        connect_args={"connect_timeout": max(1, int(settings.ready_timeout_s))},
    )
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    redis = Redis.from_url(
        str(settings.redis_url),
        socket_connect_timeout=settings.ready_timeout_s,
        socket_timeout=settings.ready_timeout_s,
    )
    return Resources(engine, sessions, redis)


def get_resources(request: Request) -> Resources:
    return request.app.state.resources


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """One session and one transaction per request, with no org set."""
    async with get_resources(request).sessions() as session, session.begin():
        yield session


async def set_org(session: AsyncSession, org_id: uuid.UUID) -> None:
    """Scope the session's current transaction to one org (row-level security).

    set_config(..., is_local => true) is SET LOCAL: it ends with the transaction, so it can't
    leak to the next request on a pooled connection. Call it inside an open transaction; the
    statement itself starts one if none is active (SQLAlchemy autobegin), and
    `in_transaction()` is asserted so it is never issued in autocommit mode.
    """
    await session.execute(
        text("SELECT set_config('app.current_org_id', :org, true)"), {"org": str(org_id)}
    )
    assert session.in_transaction(), "set_org must run inside a transaction"


def get_redis(request: Request) -> Redis:
    return get_resources(request).redis


def transaction(dependency: Callable[..., AsyncIterator[AsyncSession]]) -> Any:
    """`Depends()` for a session dependency whose exit code commits.

    FastAPI's default scope ("request") runs a yield dependency's exit code after the response
    has been sent, so the client could read stale data on its next request, and a commit that
    failed would already have been reported as success. "function" scope runs it when the
    endpoint returns, before the response: an error raised by the commit becomes the response.
    """
    return Depends(dependency, scope="function")


DbSession = Annotated[AsyncSession, transaction(get_session)]
RedisClient = Annotated[Redis, Depends(get_redis)]
