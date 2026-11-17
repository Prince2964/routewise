"""Server-level setup that migrations can't do: roles, the database, extensions, grants.

Run once per environment (and safely again) with an admin URL:

    python -m app.cli db-bootstrap --admin-url postgresql://postgres:...@host:5432/postgres

Role passwords and the database name come from DATABASE_URL (app role) and
MIGRATION_DATABASE_URL (owner role), so there is one source of truth. Needs a role that can
create roles with BYPASSRLS and create extensions (a superuser locally; see the tenancy ADR for
managed hosts).
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import unquote, urlsplit

import psycopg
from psycopg import sql

from app.config import APP_ROLE, AUTH_ROLE, OWNER_ROLE, Settings


class BootstrapError(RuntimeError):
    pass


@dataclass(frozen=True)
class Target:
    database: str
    owner_password: str
    app_password: str


def target_from(settings: Settings) -> Target:
    app = urlsplit(str(settings.database_url))
    owner = urlsplit(str(settings.migration_database_url))
    for label, parts, role in (
        ("DATABASE_URL", app, APP_ROLE),
        ("MIGRATION_DATABASE_URL", owner, OWNER_ROLE),
    ):
        if unquote(parts.username or "") != role:
            raise BootstrapError(f"{label} must connect as {role!r}")
        if not parts.password:
            raise BootstrapError(f"{label} needs a password")
    app_db, owner_db = app.path.lstrip("/"), owner.path.lstrip("/")
    if not app_db or app_db != owner_db:
        raise BootstrapError("DATABASE_URL and MIGRATION_DATABASE_URL must name the same database")
    return Target(app_db, unquote(owner.password), unquote(app.password))


def _libpq(url: str) -> str:
    return url.replace("postgresql+psycopg://", "postgresql://", 1)


def _ensure_role(conn: psycopg.Connection, name: str, options: str, password: str | None) -> None:
    exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (name,)).fetchone()
    verb = "ALTER" if exists else "CREATE"
    stmt = sql.SQL("{} ROLE {} " + options).format(sql.SQL(verb), sql.Identifier(name))
    if password is not None:
        stmt = sql.SQL("{} PASSWORD {}").format(stmt, sql.Literal(password))
    conn.execute(stmt)


def bootstrap(admin_url: str, target: Target) -> list[str]:
    """Create or update roles, the database and its server-level setup. Returns log lines."""
    done: list[str] = []
    owner, app, auth = (sql.Identifier(r) for r in (OWNER_ROLE, APP_ROLE, AUTH_ROLE))
    db = sql.Identifier(target.database)

    with psycopg.connect(_libpq(admin_url), autocommit=True) as conn:
        # The owner bypasses RLS: it runs migrations and cross-org admin commands.
        _ensure_role(
            conn, OWNER_ROLE, "LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE BYPASSRLS",
            target.owner_password,
        )  # fmt: skip
        # The API: never a superuser, never bypasses RLS, owns nothing.
        _ensure_role(
            conn, APP_ROLE, "LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS",
            target.app_password,
        )  # fmt: skip
        # Owns only the pre-org auth lookup functions; can't log in.
        _ensure_role(conn, AUTH_ROLE, "NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE BYPASSRLS", None)
        # Migrations hand the lookup functions to the auth role (ALTER FUNCTION ... OWNER).
        conn.execute(sql.SQL("GRANT {} TO {}").format(auth, owner))
        done.append(f"roles {OWNER_ROLE}, {APP_ROLE}, {AUTH_ROLE}")

        exists = conn.execute(
            "SELECT 1 FROM pg_database WHERE datname = %s", (target.database,)
        ).fetchone()
        if exists:
            conn.execute(sql.SQL("ALTER DATABASE {} OWNER TO {}").format(db, owner))
        else:
            conn.execute(sql.SQL("CREATE DATABASE {} OWNER {}").format(db, owner))
        conn.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(db))
        conn.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}, {}").format(db, owner, app))
        done.append(f"database {target.database}")

    base = _libpq(admin_url).rsplit("/", 1)[0]
    with psycopg.connect(f"{base}/{target.database}", autocommit=True) as conn:
        for ext in ("postgis", "timescaledb"):
            conn.execute(sql.SQL("CREATE EXTENSION IF NOT EXISTS {}").format(sql.Identifier(ext)))
        conn.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
        conn.execute(sql.SQL("GRANT USAGE, CREATE ON SCHEMA public TO {}").format(owner))
        # The auth role must be able to own functions in public.
        conn.execute(sql.SQL("GRANT USAGE, CREATE ON SCHEMA public TO {}").format(auth))
        conn.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(app))
        # TimescaleDB chunks don't get the hypertable's RLS policies. Revoking USAGE on
        # _timescaledb_internal would hide them, but it breaks every query by non-owner roles
        # (TimescaleDB reads that schema while planning), so migration 0003 revokes the app
        # role's privileges on the chunks themselves instead. See docs/adr/0001-tenancy.md.
        # Tables the owner creates later are usable by the app (RLS still applies).
        conn.execute(
            sql.SQL(
                "ALTER DEFAULT PRIVILEGES FOR ROLE {} IN SCHEMA public "
                "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {}"
            ).format(owner, app)
        )
        conn.execute(
            sql.SQL(
                "ALTER DEFAULT PRIVILEGES FOR ROLE {} IN SCHEMA public "
                "GRANT USAGE, SELECT ON SEQUENCES TO {}"
            ).format(owner, app)
        )
        done.append("extensions, schema privileges, default privileges")
    return done
