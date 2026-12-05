"""Migrations and the shape of the schema, checked against a real PostGIS + TimescaleDB."""

import psycopg
import pytest
from alembic import command

from app.db import Base
from app.db.models import HYPERTABLES, TENANT_TABLES
from tests.conftest import alembic_config, sync_url

pytestmark = pytest.mark.integration

ALL_TABLES = {
    "orgs", "users", "depots", "vehicles", "drivers", "addresses", "orders", "plans",
    "routes", "route_stops", "pod", "gps_pings", "refresh_tokens", "import_jobs",
    "import_rows", "import_mappings", "pincodes", "geocode_cache", "geocode_usage",
    "jobs", "plan_unserved", "plan_events", "order_events", "driver_actions", "delivery_codes",
    "tracking_links",
}  # fmt: skip
# Global reference data: no org_id, no RLS, read-only for the app role.
GLOBAL_TABLES = {"orgs", "pincodes", "geocode_cache"}
# Spatial columns: table -> column, all geography(Point, 4326).
SPATIAL = {("depots", "location"), ("addresses", "location"), ("pod", "location"),
           ("gps_pings", "location"), ("pincodes", "location"), ("routes", "path")}  # fmt: skip
LINES = {("routes", "path")}  # every other spatial column is a point


def rows(conn: psycopg.Connection, sql: str, *args: object) -> list[tuple]:
    return conn.execute(sql, args).fetchall()


def our_tables(conn: psycopg.Connection) -> set[str]:
    found = rows(
        conn,
        "SELECT tablename FROM pg_tables WHERE schemaname = 'public' "
        "AND tablename NOT IN ('spatial_ref_sys', 'alembic_version')",
    )
    return {r[0] for r in found}


def test_upgrade_downgrade_upgrade(make_database) -> None:
    urls = make_database()
    cfg = alembic_config(urls.owner)
    with psycopg.connect(sync_url(urls.owner), autocommit=True) as conn:
        command.upgrade(cfg, "head")
        assert our_tables(conn) == ALL_TABLES

        command.downgrade(cfg, "base")
        assert our_tables(conn) == set()
        leftovers = rows(conn, "SELECT proname FROM pg_proc WHERE proname = 'set_updated_at'")
        assert leftovers == []

        command.upgrade(cfg, "head")
        assert our_tables(conn) == ALL_TABLES


def test_extensions_are_installed(db) -> None:
    found = dict(rows(db, "SELECT extname, extversion FROM pg_extension"))
    assert {"postgis", "timescaledb"} <= set(found)


def test_models_and_migrations_agree(migrated_db) -> None:
    """Fails when a model changed without a migration (`alembic revision --autogenerate`)."""
    command.check(alembic_config(migrated_db.owner))


def test_models_cover_every_table() -> None:
    assert set(Base.metadata.tables) == ALL_TABLES
    assert set(TENANT_TABLES) == ALL_TABLES - GLOBAL_TABLES


def test_org_id_is_not_null_and_indexed_on_every_tenant_table(db) -> None:
    for table in TENANT_TABLES:
        nullable = rows(
            db,
            "SELECT is_nullable FROM information_schema.columns "
            "WHERE table_name = %s AND column_name = 'org_id'",
            table,
        )
        assert nullable == [("NO",)], table
        leading = rows(
            db,
            """
            SELECT 1 FROM pg_index i
            JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = i.indkey[0]
            WHERE i.indrelid = %s::regclass AND a.attname = 'org_id'
            """,
            table,
        )
        assert leading, f"{table}: no index leading with org_id"


def test_every_foreign_key_has_a_supporting_index(db) -> None:
    """Deletes on a parent look children up through these; without an index that's a scan."""
    fks = rows(
        db,
        """
        SELECT c.conrelid::regclass::text, c.conname,
               array_agg(a.attname ORDER BY k.ord)
        FROM pg_constraint c
        CROSS JOIN LATERAL unnest(c.conkey) WITH ORDINALITY AS k(attnum, ord)
        JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.attnum
        WHERE c.contype = 'f' AND c.connamespace = 'public'::regnamespace
        GROUP BY 1, 2
        """,
    )
    assert fks
    for table, name, cols in fks:
        # For (org_id, x_id) the selective column is x_id; for a plain org FK it's org_id.
        key = next((c for c in cols if c != "org_id"), "org_id")
        found = rows(
            db,
            """
            SELECT 1 FROM pg_index i
            JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = i.indkey[0]
            WHERE i.indrelid = %s::regclass AND a.attname = %s
            """,
            table,
            key,
        )
        assert found, f"{table}.{name}: no index leading with {key}"


def test_spatial_columns_are_geography_points_with_gist_indexes(db) -> None:
    geo = rows(
        db,
        "SELECT f_table_name, f_geography_column, type, srid FROM geography_columns "
        "WHERE f_table_schema = 'public'",
    )
    assert {(t, c) for t, c, _, _ in geo} == SPATIAL
    for t, c, kind, srid in geo:
        assert srid == 4326, (t, c)
        assert kind == ("LineString" if (t, c) in LINES else "Point"), (t, c, kind)
    for table, column in SPATIAL:
        gist = rows(
            db,
            "SELECT indexdef FROM pg_indexes WHERE tablename = %s AND indexdef LIKE %s",
            table,
            f"%USING gist ({column})%",
        )
        assert gist, f"{table}.{column}: no GiST index"


def test_gps_pings_is_a_hypertable(db) -> None:
    dims = rows(
        db,
        "SELECT hypertable_name, column_name, time_interval FROM timescaledb_information.dimensions",
    )
    assert [(t, c) for t, c, _ in dims] == [(t, col) for t, (col, _) in HYPERTABLES.items()]
    assert str(dims[0][2]) == "1 day, 0:00:00"


def test_updated_at_triggers_on_every_table_but_gps_pings(db) -> None:
    triggers = rows(
        db,
        "SELECT event_object_table FROM information_schema.triggers "
        "WHERE trigger_name LIKE 'trg_%%_updated_at' AND event_manipulation = 'UPDATE'",
    )
    # Tables without updated_at: pings (append-only), staged import rows, reference data.
    no_updated_at = {
        "gps_pings", "import_rows", "pincodes", "geocode_cache", "geocode_usage", "plan_unserved",
        "plan_events", "order_events", "driver_actions",
    }  # fmt: skip
    assert {t for (t,) in triggers} == ALL_TABLES - no_updated_at
