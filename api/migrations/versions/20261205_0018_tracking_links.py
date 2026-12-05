"""Customer tracking links (#18).

- tracking_links: one per route stop, made when the route starts. Holds the SHA-256 of the
  link's token (the token is derived from the stop and a server key, never stored), when it
  expires, and when the "on the way" and "you're next" texts went out. Tenant table, RLS.
- tracking_link_find(token_hash): the public tracking page has no session, so the org isn't
  known until the link is found. SECURITY DEFINER, owned by routewise_auth (BYPASSRLS) like
  pod_cleanup_orgs (0016), with only the column privileges it needs; it returns the org, the
  stop and the expiry for one hash, nothing else. The page itself then reads under RLS.

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-05 23:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0018"
down_revision: str | Sequence[str] | None = "0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "routewise_app"
AUTH_ROLE = "routewise_auth"
ORG = "(SELECT app_current_org_id())"
FIND_FN = "tracking_link_find(hash bytea)"


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "tracking_links",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("route_stop_id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.LargeBinary(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("next_sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("length(token_hash) = 32", name=op.f("ck_tracking_links_token_hash")),
        sa.ForeignKeyConstraint(
            ["org_id", "route_stop_id"],
            ["route_stops.org_id", "route_stops.id"],
            name=op.f("fk_tracking_links_org_id_route_stop_id_route_stops"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["org_id"], ["orgs.id"], name=op.f("fk_tracking_links_org_id_orgs")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tracking_links")),
        sa.UniqueConstraint(
            "org_id", "route_stop_id", name=op.f("uq_tracking_links_org_id_route_stop_id")
        ),
        sa.UniqueConstraint("token_hash", name=op.f("uq_tracking_links_token_hash")),
    )
    op.create_index(
        "ix_tracking_links_route_stop_id", "tracking_links", ["route_stop_id"], unique=False
    )
    op.execute("ALTER TABLE tracking_links ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE tracking_links FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY tenant_isolation ON tracking_links "
        f"USING (org_id = {ORG}) WITH CHECK (org_id = {ORG})"
    )
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON tracking_links TO {APP_ROLE}")
    op.execute(
        "CREATE TRIGGER trg_tracking_links_updated_at BEFORE UPDATE ON tracking_links "
        "FOR EACH ROW EXECUTE FUNCTION set_updated_at()"
    )

    op.execute(
        f"GRANT SELECT (org_id, route_stop_id, token_hash, expires_at) "
        f"ON tracking_links TO {AUTH_ROLE}"
    )
    op.execute(
        f"""
        CREATE FUNCTION {FIND_FN}
        RETURNS TABLE (org_id uuid, route_stop_id uuid, expires_at timestamptz)
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, pg_temp
        AS $$
            SELECT t.org_id, t.route_stop_id, t.expires_at FROM public.tracking_links t
            WHERE t.token_hash = hash
        $$
        """
    )
    op.execute(f"ALTER FUNCTION {FIND_FN} OWNER TO {AUTH_ROLE}")
    op.execute(f"REVOKE ALL ON FUNCTION {FIND_FN} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {FIND_FN} TO {APP_ROLE}")


def downgrade() -> None:
    """Downgrade schema."""
    op.execute(f"DROP FUNCTION {FIND_FN}")
    op.drop_table("tracking_links")
