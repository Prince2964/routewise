"""Tenant isolation (#9) through row-level security, tested as the API's database role.

Two orgs get a row in every tenant table. Connected as routewise_app (as the API is), org A
must not be able to read, update, delete or insert org B's rows, through any table, with raw
SQL; and with no org set, every table is empty. The table list comes from the models, and a
catalog check catches any table with org_id that lacks a policy.
"""

import random
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient
from psycopg import errors, sql
from sqlalchemy import select, text

from app.auth.deps import TenantSession
from app.config import APP_ROLE, AUTH_ROLE, OWNER_ROLE, load_settings
from app.db.models import TENANT_TABLES, User
from app.errors import AppError
from app.main import create_app
from tests.conftest import sync_url
from tests.seed import Seed

pytestmark = pytest.mark.integration

TABLES = ("orgs", *TENANT_TABLES)
KEY = {
    "gps_pings": "device_id",
    "import_rows": "job_id",
    "geocode_usage": "provider",
    "plan_unserved": "plan_id",
}  # primary identifying column (default: id)
ORG = {"orgs": "id"}  # the org column (default: org_id)
PING_DAYS = ("2026-01-05", "2026-01-06", "2026-01-07")  # three days = three chunks


def key_col(table: str) -> str:
    return KEY.get(table, "id")


def org_col(table: str) -> str:
    return ORG.get(table, "org_id")


@dataclass
class Tenant:
    org: uuid.UUID
    keys: dict[str, object]  # table -> the key of this org's row
    admin_email: str


def build_tenant(seed: Seed) -> Tenant:
    org = seed.org()
    depot = seed.depot(org)
    vehicle = seed.vehicle(org, depot)
    driver = seed.driver(org)
    address = seed.address(org)
    plan = seed.plan(org, depot)
    order = seed.order(org, address, plan_id=plan)
    route = seed.route(org, plan, vehicle)
    stop = seed.stop(org, route, order, 1)
    user = seed.user(org)
    email = seed.conn.execute("SELECT email FROM users WHERE id = %s", (user,)).fetchone()[0]
    device = f"dev-{uuid.uuid4().hex[:8]}"
    for day in PING_DAYS:
        seed.ping(org, device, f"{day}T09:00:00+05:30", driver=driver)
    keys = {
        "orgs": org,
        "users": user,
        "depots": depot,
        "vehicles": vehicle,
        "drivers": driver,
        "addresses": address,
        "orders": order,
        "plans": plan,
        "routes": route,
        "route_stops": stop,
        "pod": seed.pod(org, stop),
        "gps_pings": device,
        "refresh_tokens": seed.refresh_token(org, user),
        "import_jobs": (job := seed.import_job(org)),
        "import_rows": seed.import_row(org, job),
        "import_mappings": seed.import_mapping(org),
        "geocode_usage": seed.geocode_usage(org),
        "jobs": seed.job(org, plan),
        "plan_unserved": seed.plan_unserved(org, plan, order),
        "plan_events": seed.plan_event(org, plan),
        "order_events": seed.order_event(org, order),
        "driver_actions": seed.driver_action(org, route),
        "delivery_codes": seed.delivery_code(org, stop),
        "tracking_links": seed.tracking_link(org, stop),
    }
    assert set(keys) == set(TABLES), "add a row for every tenant table"
    return Tenant(org, keys, email)


@pytest.fixture(scope="module")
def tenants(migrated_db) -> tuple[Tenant, Tenant]:
    """Orgs A and B with a row in every tenant table (committed, as the owner)."""
    with psycopg.connect(sync_url(migrated_db.owner)) as conn:
        seed = Seed(conn)
        a, b = build_tenant(seed), build_tenant(seed)
        conn.commit()
    return a, b


@pytest.fixture
def app_conn(migrated_db) -> Iterator[psycopg.Connection]:
    """A fresh connection as routewise_app; each test's transaction is rolled back."""
    with psycopg.connect(sync_url(migrated_db.app)) as conn:
        try:
            yield conn
        finally:
            conn.rollback()


def as_org(conn: psycopg.Connection, org: uuid.UUID | str) -> None:
    conn.execute("SELECT set_config('app.current_org_id', %s, true)", (str(org),))


def q(template: str, table: str) -> sql.Composed:
    return sql.SQL(template).format(
        t=sql.Identifier(table), k=sql.Identifier(key_col(table)), o=sql.Identifier(org_col(table))
    )


def rejects(
    conn: psycopg.Connection,
    error: type[Exception],
    stmt: object,
    args: tuple = (),
    match: str | None = None,
) -> None:
    with pytest.raises(error, match=match), conn.transaction():
        conn.execute(stmt, args)


# A policy violation, not a missing grant (both are InsufficientPrivilege).
RLS_VIOLATION = "violates row-level security policy"


# ------------------------------------------------------------------ every table: A vs B


@pytest.mark.parametrize("table", TABLES)
def test_org_a_reads_only_its_own_rows(app_conn, tenants, table) -> None:
    a, b = tenants
    as_org(app_conn, a.org)
    orgs = {r[0] for r in app_conn.execute(q("SELECT DISTINCT {o} FROM {t}", table))}
    assert orgs == {a.org}
    mine = app_conn.execute(q("SELECT count(*) FROM {t} WHERE {k} = %s", table), (a.keys[table],))
    theirs = app_conn.execute(q("SELECT count(*) FROM {t} WHERE {k} = %s", table), (b.keys[table],))
    assert mine.fetchone()[0] >= 1
    assert theirs.fetchone()[0] == 0


@pytest.mark.parametrize("table", TABLES)
def test_org_a_cannot_update_org_b(app_conn, tenants, table) -> None:
    a, b = tenants
    as_org(app_conn, a.org)
    cur = app_conn.execute(q("UPDATE {t} SET {o} = {o} WHERE {k} = %s", table), (b.keys[table],))
    assert cur.rowcount == 0


@pytest.mark.parametrize("table", TABLES)
def test_org_a_cannot_delete_org_b(app_conn, tenants, migrated_db, table) -> None:
    a, b = tenants
    as_org(app_conn, a.org)
    stmt = q("DELETE FROM {t} WHERE {k} = %s", table)
    if table == "orgs":  # the app role has no DELETE on orgs at all
        rejects(app_conn, errors.InsufficientPrivilege, stmt, (b.keys[table],))
    else:
        assert app_conn.execute(stmt, (b.keys[table],)).rowcount == 0
    with psycopg.connect(sync_url(migrated_db.owner)) as owner:
        still = owner.execute(q("SELECT count(*) FROM {t} WHERE {k} = %s", table), (b.keys[table],))
        assert still.fetchone()[0] >= 1


@pytest.mark.parametrize("table", TABLES)
def test_org_a_cannot_insert_into_org_b(app_conn, tenants, table) -> None:
    """Copy one of A's rows with a new key and org B's id: refused by the policy's WITH CHECK
    (or, for orgs, by the missing INSERT privilege)."""
    a, b = tenants
    as_org(app_conn, a.org)
    new_key = f"dev-{uuid.uuid4().hex[:8]}" if table == "gps_pings" else str(uuid.uuid4())
    stmt = sql.SQL(
        "INSERT INTO {t} SELECT (jsonb_populate_record(NULL::{t}, to_jsonb(r) "
        "|| jsonb_build_object({kn}, %s::text, {on}, %s::text))).* FROM {t} r WHERE {k} = %s"
    ).format(
        t=sql.Identifier(table),
        k=sql.Identifier(key_col(table)),
        kn=sql.Literal(key_col(table)),
        on=sql.Literal(org_col(table)),
    )
    match = "permission denied" if table == "orgs" else RLS_VIOLATION
    args = (new_key, str(b.org), a.keys[table])
    rejects(app_conn, errors.InsufficientPrivilege, stmt, args, match)


@pytest.mark.parametrize("table", TABLES)
def test_org_a_cannot_move_a_row_to_org_b(app_conn, tenants, table) -> None:
    a, b = tenants
    as_org(app_conn, a.org)
    stmt = q("UPDATE {t} SET {o} = %s WHERE {k} = %s", table)
    rejects(app_conn, errors.InsufficientPrivilege, stmt, (b.org, a.keys[table]), RLS_VIOLATION)


@pytest.mark.parametrize("table", TABLES)
def test_no_org_set_means_no_rows(app_conn, tenants, table) -> None:
    assert app_conn.execute(q("SELECT count(*) FROM {t}", table)).fetchone()[0] == 0
    as_org(app_conn, "")  # set but empty: same
    assert app_conn.execute(q("SELECT count(*) FROM {t}", table)).fetchone()[0] == 0


def test_no_org_set_means_no_inserts(app_conn, tenants) -> None:
    a, _ = tenants
    rejects(
        app_conn,
        errors.InsufficientPrivilege,
        "INSERT INTO depots (org_id, name, location) VALUES (%s, 'X', 'SRID=4326;POINT(77 28)')",
        (a.org,),
        RLS_VIOLATION,
    )


def test_malformed_org_setting_is_an_error_not_a_match(app_conn, tenants) -> None:
    as_org(app_conn, "not-a-uuid")
    rejects(app_conn, errors.InvalidTextRepresentation, "SELECT count(*) FROM users")


def test_org_setting_ends_with_the_transaction(app_conn, tenants) -> None:
    a, _ = tenants
    as_org(app_conn, a.org)
    assert app_conn.execute("SELECT count(*) FROM depots").fetchone()[0] >= 1
    app_conn.commit()
    assert app_conn.execute("SELECT count(*) FROM depots").fetchone()[0] == 0


# ------------------------------------------------------------------ catalog checks


def test_every_table_with_org_id_has_forced_rls_and_a_policy(app_conn) -> None:
    """The CI check: fails when a new table with org_id ships without a policy."""
    rows = app_conn.execute(
        """
        SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity,
               EXISTS (SELECT 1 FROM pg_policy p WHERE p.polrelid = c.oid
                       AND pg_get_expr(p.polqual, p.polrelid) LIKE '%app_current_org_id%'
                       AND pg_get_expr(p.polwithcheck, p.polrelid) LIKE '%app_current_org_id%')
        FROM pg_class c
        WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r', 'p')
          AND (EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid = c.oid
                       AND a.attname = 'org_id' AND NOT a.attisdropped)
               OR c.relname = 'orgs')
        """
    ).fetchall()
    assert {r[0] for r in rows} == set(TABLES)
    missing = [name for name, rls, forced, policy in rows if not (rls and forced and policy)]
    assert missing == []


@pytest.mark.parametrize("table", TABLES)
def test_app_role_privileges(app_conn, table) -> None:
    """So the isolation tests above fail on policies, not on missing grants."""
    full = {"SELECT", "INSERT", "UPDATE", "DELETE"}
    expected = {"SELECT", "UPDATE"} if table == "orgs" else full
    check = "SELECT has_table_privilege(%s, %s, %s)"
    got = {p for p in full if app_conn.execute(check, (APP_ROLE, table, p)).fetchone()[0]}
    assert got == expected


def test_app_role_cannot_bypass_rls(app_conn) -> None:
    row = app_conn.execute(
        """
        SELECT r.rolsuper, r.rolbypassrls, r.rolcreaterole, r.rolcreatedb,
               EXISTS (SELECT 1 FROM pg_class c WHERE c.relowner = r.oid
                       AND c.relnamespace = 'public'::regnamespace),
               pg_has_role(r.oid, %s, 'MEMBER'), pg_has_role(r.oid, %s, 'MEMBER')
        FROM pg_roles r WHERE r.rolname = current_user
        """,
        (OWNER_ROLE, AUTH_ROLE),
    ).fetchone()
    assert app_conn.execute("SELECT current_user").fetchone()[0] == APP_ROLE
    assert row == (False, False, False, False, False, False, False)


def test_auth_lookup_functions_are_tightly_scoped(app_conn) -> None:
    rows = app_conn.execute(
        """
        SELECT p.proname, p.prosecdef, pg_get_userbyid(p.proowner), p.proconfig,
               pg_get_function_result(p.oid),
               has_function_privilege('public', p.oid, 'EXECUTE'),
               has_function_privilege(%s, p.oid, 'EXECUTE')
        FROM pg_proc p WHERE p.proname LIKE 'auth_find_%%'
        """,
        (APP_ROLE,),
    ).fetchall()
    assert {r[0] for r in rows} == {
        "auth_find_user_by_email",
        "auth_find_active_driver_by_phone",
        "auth_find_refresh_token",
    }
    for name, secdef, owner, config, result, public_exec, app_exec in rows:
        assert secdef and owner == AUTH_ROLE, name
        assert any(c.startswith("search_path=") for c in config), name
        assert result == "TABLE(id uuid, org_id uuid)", name  # ids only, never secrets
        assert (public_exec, app_exec) == (False, True), name


def test_auth_role_reads_only_the_columns_it_needs(app_conn) -> None:
    check = "SELECT has_column_privilege(%s, %s, %s, 'SELECT')"
    for table, column, allowed in (
        ("users", "email", True),
        ("users", "org_id", True),
        ("users", "password_hash", False),
        ("users", "name", False),
        ("refresh_tokens", "token_hash", True),
        ("refresh_tokens", "family_id", False),
        ("orders", "id", False),
    ):
        got = app_conn.execute(check, (AUTH_ROLE, table, column)).fetchone()[0]
        assert got is allowed, (table, column)
    login = app_conn.execute("SELECT rolcanlogin FROM pg_roles WHERE rolname = %s", (AUTH_ROLE,))
    assert login.fetchone()[0] is False


def test_lookups_return_only_ids(app_conn, tenants) -> None:
    a, _ = tenants
    row = app_conn.execute("SELECT * FROM auth_find_user_by_email(%s)", (a.admin_email,))
    assert row.fetchone() == (a.keys["users"], a.org)
    assert (
        app_conn.execute("SELECT * FROM auth_find_user_by_email('nobody@x.test')").fetchall() == []
    )


# ------------------------------------------------------------------ TimescaleDB chunks


def chunks(conn: psycopg.Connection) -> list[str]:
    rows = conn.execute(
        "SELECT format('%I.%I', chunk_schema, chunk_name) FROM timescaledb_information.chunks "
        "WHERE hypertable_name = 'gps_pings' ORDER BY range_start"
    )
    return [r[0] for r in rows]


def test_pings_across_three_chunks_are_isolated(app_conn, tenants) -> None:
    a, b = tenants
    as_org(app_conn, a.org)
    days = app_conn.execute(
        "SELECT DISTINCT (time AT TIME ZONE 'Asia/Kolkata')::date::text, org_id FROM gps_pings "
        "WHERE device_id IN (%s, %s) ORDER BY 1",
        (a.keys["gps_pings"], b.keys["gps_pings"]),
    ).fetchall()
    assert days == [(d, a.org) for d in PING_DAYS]
    assert len(chunks(app_conn)) >= 3


def test_app_inserts_that_create_a_new_chunk_work(migrated_db, tenants) -> None:
    """(a) a ping on a new day creates a chunk; (b) it reads back through the hypertable; and
    the new chunk's copied grants are revoked by the job's function."""
    a, b = tenants
    day = datetime(2025, 1, 1, tzinfo=UTC) + timedelta(days=random.randrange(300))
    with psycopg.connect(sync_url(migrated_db.app)) as conn:
        before = set(chunks(conn))
        as_org(conn, a.org)
        driver = a.keys["drivers"]
        conn.execute(
            "INSERT INTO gps_pings (org_id, device_id, time, driver_id, location) "
            "VALUES (%s, %s, %s, %s, 'SRID=4326;POINT(77.2 28.6)')",
            (a.org, a.keys["gps_pings"], day, driver),
        )
        conn.commit()
        new = set(chunks(conn)) - before
        assert len(new) == 1
        (chunk,) = new

        as_org(conn, a.org)
        assert conn.execute(
            "SELECT count(*) FROM gps_pings WHERE time = %s", (day,)
        ).fetchone() == (1,)
        as_org(conn, b.org)  # (c) org B can't see it
        assert conn.execute(
            "SELECT count(*) FROM gps_pings WHERE time = %s", (day,)
        ).fetchone() == (0,)
        conn.rollback()

    with psycopg.connect(sync_url(migrated_db.owner), autocommit=True) as owner:
        owner.execute("SELECT revoke_app_chunk_privileges()")
    with psycopg.connect(sync_url(migrated_db.app)) as conn:
        rejects(conn, errors.InsufficientPrivilege, sql.SQL("SELECT count(*) FROM {}").format(
            sql.SQL(chunk)))  # fmt: skip


def test_app_role_cannot_read_chunks_directly(app_conn, tenants) -> None:
    """Chunks have no RLS of their own: reading one directly would show every org's pings, so
    the app role must have no privileges on them."""
    found = chunks(app_conn)
    assert found
    for chunk in found:
        rejects(app_conn, errors.InsufficientPrivilege, sql.SQL("SELECT 1 FROM {}").format(
            sql.SQL(chunk)))  # fmt: skip


def test_chunk_privilege_job_is_scheduled(app_conn) -> None:
    row = app_conn.execute(
        "SELECT schedule_interval::text, owner FROM timescaledb_information.jobs "
        "WHERE proc_name = 'revoke_app_chunk_privileges'"
    ).fetchone()
    assert row == ("00:01:00", OWNER_ROLE)


# ------------------------------------------------------------------ API: TenantSession


@pytest.fixture
def api(migrated_db, live_settings, tenants) -> Iterator[TestClient]:
    """The real app plus test-only routes. The routes are added here, never in create_app()."""
    router = APIRouter(prefix="/v1/_test")

    @router.get("/users")
    async def users(session: TenantSession) -> list[str]:
        # No org filter on purpose: row-level security alone must isolate.
        return [str(o) for o in await session.scalars(select(User.org_id))]

    @router.get("/users/{user_id}")
    async def user(user_id: uuid.UUID, session: TenantSession) -> dict:
        found = await session.get(User, user_id)
        if found is None:
            raise AppError("not found", code="not_found", status_code=404)
        return {"id": str(found.id)}

    @router.get("/session")
    async def session_state(session: TenantSession) -> dict:
        row = (
            await session.execute(
                text(
                    "SELECT current_setting('app.current_org_id', true), pg_backend_pid(), "
                    "now() = transaction_timestamp(), current_user"
                )
            )
        ).one()
        return {
            "org": row[0],
            "pid": row[1],
            "inTransaction": session.in_transaction(),
            "user": row[3],
        }

    settings = load_settings(
        app_env="test",
        database_url=migrated_db.app,
        migration_database_url=migrated_db.owner,
        redis_url=str(live_settings.redis_url),
        redis_key_prefix=f"rwtest:{uuid.uuid4().hex}:",
    )
    app = create_app(settings)
    app.include_router(router)
    with TestClient(app) as client:
        yield client


def bearer(tenant: Tenant, role: str = "dispatcher") -> dict[str, str]:
    from app.auth.tokens import create_access_token

    settings = load_settings(app_env="test")
    token = create_access_token(
        settings, user_id=tenant.keys["users"], org_id=tenant.org, role=role, now=datetime.now(UTC)
    )
    return {"Authorization": f"Bearer {token}"}


def test_tenant_session_sees_the_tokens_org(api, tenants) -> None:
    a, _ = tenants
    body = api.get("/v1/_test/session", headers=bearer(a)).json()
    assert body["org"] == str(a.org)
    assert body["inTransaction"] is True
    assert body["user"] == APP_ROLE


def test_org_setting_does_not_outlive_the_request(api, tenants, migrated_db) -> None:
    """The next transaction on the same pooled connection starts with no org."""
    a, b = tenants
    first = api.get("/v1/_test/session", headers=bearer(a)).json()
    second = api.get("/v1/_test/session", headers=bearer(b)).json()
    assert first["pid"] == second["pid"]  # same pooled connection
    assert second["org"] == str(b.org)


def test_rls_alone_isolates_api_queries(api, tenants) -> None:
    a, b = tenants
    orgs = set(api.get("/v1/_test/users", headers=bearer(a)).json())
    assert orgs == {str(a.org)}
    assert api.get(f"/v1/_test/users/{a.keys['users']}", headers=bearer(a)).status_code == 200
    assert api.get(f"/v1/_test/users/{b.keys['users']}", headers=bearer(a)).status_code == 404


def test_test_routes_are_not_in_the_real_app() -> None:
    paths = set(create_app(load_settings(app_env="test")).openapi()["paths"])
    assert not any(p.startswith("/v1/_test") for p in paths)


# ------------------------------------------------------------------ /ready role check


def test_ready_fails_in_strict_mode_when_connected_as_the_owner(migrated_db) -> None:
    import asyncio

    from app.api.health import UnsafeDatabaseRole, default_checks
    from app.deps import create_resources

    async def run(url: str, strict: bool) -> None:
        settings = load_settings(app_env="test", database_url=url)
        resources = create_resources(settings)
        try:
            await default_checks(resources, strict_role=strict)["database"]()
        finally:
            await resources.aclose()

    asyncio.run(run(migrated_db.app, strict=True))  # the app role is fine
    with pytest.raises(UnsafeDatabaseRole, match="BYPASSRLS"):
        asyncio.run(run(migrated_db.owner, strict=True))
    asyncio.run(run(migrated_db.owner, strict=False))  # outside prod: only logged
