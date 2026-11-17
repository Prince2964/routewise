"""Shared resources (database engine, Redis client) and the FastAPI dependencies that use them.

The engine and Redis client are created when the app starts and closed when it stops (see
`lifespan` in app.main). Neither connects until first used, so the app starts even if
Postgres or Redis is down; GET /ready reports that.

`get_session` gives each request one AsyncSession inside one transaction: committed if the
endpoint returns, rolled back if it raises. Tenant scoping (#9) hooks in right after the
transaction begins, e.g. `SET LOCAL app.current_org_id = ...`, which lasts exactly as long as that
transaction.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request
from redis.asyncio import Redis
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
    """One session and one transaction per request."""
    async with get_resources(request).sessions() as session, session.begin():
        # #9: tenant scoping goes here, inside the transaction, e.g.
        #   await session.execute(text("SELECT set_config('app.current_org_id', :org, true)"), ...)
        yield session


def get_redis(request: Request) -> Redis:
    return get_resources(request).redis


DbSession = Annotated[AsyncSession, Depends(get_session)]
RedisClient = Annotated[Redis, Depends(get_redis)]
