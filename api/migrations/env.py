"""Alembic environment: async engine (psycopg 3), URL from MIGRATION_DATABASE_URL.

Override the URL with `alembic -x url=postgresql+psycopg://... upgrade head` (tests do this).
"""

from __future__ import annotations

import asyncio
import selectors
import sys

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

from app.config import get_settings
from app.db import Base
from app.log import configure_logging

# Objects that belong to extensions (PostGIS, TimescaleDB), not to us.
EXTENSION_SCHEMAS = {"tiger", "tiger_data", "topology", "timescaledb_information"}
EXTENSION_TABLES = {"spatial_ref_sys"}

target_metadata = Base.metadata


def include_object(obj, name, type_, reflected, compare_to) -> bool:
    if type_ == "table" and reflected and compare_to is None:
        return name not in EXTENSION_TABLES and not (name or "").startswith("_")
    return True


def include_name(name, type_, parent_names) -> bool:
    if type_ == "schema":
        return name in (None, "public")
    return True


def _url() -> str:
    # Migrations run as the owner role (MIGRATION_DATABASE_URL), never as the app role.
    return context.get_x_argument(as_dictionary=True).get("url") or str(
        get_settings().migration_database_url
    )


def _configure(**kwargs: object) -> None:
    context.configure(
        target_metadata=target_metadata,
        include_object=include_object,
        include_name=include_name,
        compare_type=True,
        compare_server_default=True,
        **kwargs,
    )


def run_offline() -> None:
    _configure(url=_url(), literal_binds=True, dialect_opts={"paramstyle": "named"})
    with context.begin_transaction():
        context.run_migrations()


def _run_sync(connection: Connection) -> None:
    _configure(connection=connection)
    with context.begin_transaction():
        context.run_migrations()


async def _run_async() -> None:
    engine = create_async_engine(_url(), poolclass=pool.NullPool)
    async with engine.connect() as conn:
        await conn.run_sync(_run_sync)
    await engine.dispose()


def run_online() -> None:
    connection = context.config.attributes.get("connection")
    if connection is not None:  # called from code that already has a connection
        _run_sync(connection)
        return
    # Psycopg's async mode needs a selector loop; Windows defaults to Proactor.
    factory = (
        (lambda: asyncio.SelectorEventLoop(selectors.SelectSelector()))
        if sys.platform == "win32"
        else None
    )
    asyncio.run(_run_async(), loop_factory=factory)


if context.config.attributes.get("configure_logging", True):
    settings = get_settings()
    configure_logging(settings.log_level, "console")

if context.is_offline_mode():
    run_offline()
else:
    run_online()
