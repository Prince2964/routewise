"""Row-level security (#9): tenant policies, app role grants, pre-org auth lookups.

See docs/adr/0001-tenancy.md. Needs the roles from `python -m app.cli db-bootstrap`.

- app_current_org_id(): the org set for the transaction (SET LOCAL app.current_org_id), or
  NULL when unset, so a missing setting matches no rows.
- Every tenant table: RLS enabled and forced, one policy for all commands (USING + WITH CHECK).
- orgs: the app sees and updates only its own org; creating orgs is an admin (owner) action.
- auth_find_*: SECURITY DEFINER lookups owned by routewise_auth (BYPASSRLS) that return only
  (id, org_id), for the auth steps that run before the org is known.
- revoke_app_chunk_privileges(): TimescaleDB chunks don't get the hypertable's RLS policies but
  do copy its grants, so the app role could read every org's rows from a chunk directly. This
  revokes the app role's privileges on all chunks (queries through the hypertable don't need
  them); it runs now and as a TimescaleDB job every minute, for chunks created later.

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-17 21:00:00.000000

"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003"
down_revision: str | Sequence[str] | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen here on purpose (migrations don't import app code).
APP_ROLE = "routewise_app"
AUTH_ROLE = "routewise_auth"
TENANT_TABLES = (
    "users", "depots", "vehicles", "drivers", "addresses", "orders", "plans", "routes",
    "route_stops", "pod", "gps_pings", "refresh_tokens",
)  # fmt: skip

ORG = "(SELECT app_current_org_id())"  # evaluated once per query, not per row

LOOKUPS = {
    # name(args): (returns, body)
    "auth_find_user_by_email(p_email text)": (
        "SELECT u.id, u.org_id FROM public.users u WHERE u.email = lower(p_email)"
    ),
    "auth_find_active_driver_by_phone(p_phone text)": (
        "SELECT u.id, u.org_id FROM public.users u "
        "WHERE u.phone = p_phone AND u.role = 'driver' AND u.is_active"
    ),
    "auth_find_refresh_token(p_hash bytea)": (
        "SELECT t.id, t.org_id FROM public.refresh_tokens t WHERE t.token_hash = p_hash"
    ),
}


def upgrade() -> None:
    op.execute(
        """
        CREATE FUNCTION app_current_org_id() RETURNS uuid
        LANGUAGE sql STABLE PARALLEL SAFE
        AS $$ SELECT NULLIF(current_setting('app.current_org_id', true), '')::uuid $$
        """
    )

    for table in TENANT_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} "
            f"USING (org_id = {ORG}) WITH CHECK (org_id = {ORG})"
        )
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO {APP_ROLE}")

    op.execute("ALTER TABLE orgs ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE orgs FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY tenant_isolation ON orgs USING (id = {ORG}) WITH CHECK (id = {ORG})")
    op.execute(f"REVOKE ALL ON orgs FROM {APP_ROLE}")
    op.execute(f"GRANT SELECT, UPDATE ON orgs TO {APP_ROLE}")

    # The auth role reads only the columns the lookups need.
    op.execute(f"GRANT SELECT (id, org_id, email, phone, role, is_active) ON users TO {AUTH_ROLE}")
    op.execute(f"GRANT SELECT (id, org_id, token_hash) ON refresh_tokens TO {AUTH_ROLE}")
    for signature, body in LOOKUPS.items():
        op.execute(
            f"""
            CREATE FUNCTION {signature} RETURNS TABLE (id uuid, org_id uuid)
            LANGUAGE sql STABLE SECURITY DEFINER
            SET search_path = pg_catalog, pg_temp
            AS $$ {body} $$
            """
        )
        op.execute(f"ALTER FUNCTION {signature} OWNER TO {AUTH_ROLE}")
        op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO {APP_ROLE}")

    op.execute(
        f"""
        CREATE FUNCTION revoke_app_chunk_privileges(job_id integer DEFAULT NULL,
                                                    config jsonb DEFAULT NULL)
        RETURNS void LANGUAGE plpgsql
        SET search_path = pg_catalog, public
        AS $$
        DECLARE
            chunk text;
        BEGIN
            FOR chunk IN
                SELECT format('%I.%I', c.chunk_schema, c.chunk_name)
                FROM timescaledb_information.chunks c
                WHERE c.hypertable_schema = 'public'
                  AND has_table_privilege('{APP_ROLE}', format('%I.%I', c.chunk_schema, c.chunk_name),
                                          'SELECT, INSERT, UPDATE, DELETE')
            LOOP
                EXECUTE format('REVOKE ALL ON %s FROM {APP_ROLE}', chunk);
            END LOOP;
        END
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION revoke_app_chunk_privileges(integer, jsonb) FROM PUBLIC")
    op.execute("SELECT revoke_app_chunk_privileges()")
    op.execute(
        "SELECT add_job('revoke_app_chunk_privileges', INTERVAL '1 minute', initial_start => now())"
    )


def downgrade() -> None:
    op.execute(
        "SELECT delete_job(job_id) FROM timescaledb_information.jobs "
        "WHERE proc_name = 'revoke_app_chunk_privileges'"
    )
    op.execute("DROP FUNCTION revoke_app_chunk_privileges(integer, jsonb)")
    for signature in LOOKUPS:
        op.execute(f"DROP FUNCTION {signature}")
    op.execute(f"REVOKE ALL ON refresh_tokens FROM {AUTH_ROLE}")
    op.execute(f"REVOKE ALL ON users FROM {AUTH_ROLE}")

    for table in (*TENANT_TABLES, "orgs"):
        op.execute(f"DROP POLICY tenant_isolation ON {table}")
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
    op.execute("DROP FUNCTION app_current_org_id()")
