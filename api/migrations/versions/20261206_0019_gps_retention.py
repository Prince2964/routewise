"""GPS history retention (#88).

- orgs.gps_retention_days (90 by default, 1 to 3650): phone GPS pings are deleted this long
  after they were recorded.
- gps_cleanup_orgs(as_of): the orgs with pings older than their retention. Like
  pod_cleanup_orgs (0016) it is SECURITY DEFINER, owned by routewise_auth (BYPASSRLS), with only
  the column privileges it needs, and returns org IDs only; the deleting runs per org under RLS.

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-06 00:30:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0019"
down_revision: str | Sequence[str] | None = "0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "routewise_app"
AUTH_ROLE = "routewise_auth"
CLEANUP_FN = "gps_cleanup_orgs(as_of timestamptz)"


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "orgs",
        sa.Column("gps_retention_days", sa.Integer(), server_default=sa.text("90"), nullable=False),
    )
    op.create_check_constraint(
        op.f("ck_orgs_gps_retention"), "orgs", "gps_retention_days BETWEEN 1 AND 3650"
    )
    op.execute(f"GRANT SELECT (gps_retention_days) ON orgs TO {AUTH_ROLE}")
    op.execute(f"GRANT SELECT (org_id, time) ON gps_pings TO {AUTH_ROLE}")
    # Each org's oldest ping, found through ix_gps_pings_org_id_time (one index probe per org).
    op.execute(
        f"""
        CREATE FUNCTION {CLEANUP_FN} RETURNS TABLE (org_id uuid)
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, pg_temp
        AS $$
            SELECT o.id FROM public.orgs o
            WHERE EXISTS (
                SELECT 1 FROM public.gps_pings g
                WHERE g.org_id = o.id
                  AND g.time < as_of - make_interval(days => o.gps_retention_days)
            )
            ORDER BY o.id
        $$
        """
    )
    op.execute(f"ALTER FUNCTION {CLEANUP_FN} OWNER TO {AUTH_ROLE}")
    op.execute(f"REVOKE ALL ON FUNCTION {CLEANUP_FN} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {CLEANUP_FN} TO {APP_ROLE}")


def downgrade() -> None:
    """Downgrade schema."""
    op.execute(f"DROP FUNCTION {CLEANUP_FN}")
    op.execute(f"REVOKE SELECT (org_id, time) ON gps_pings FROM {AUTH_ROLE}")
    op.execute(f"REVOKE SELECT (gps_retention_days) ON orgs FROM {AUTH_ROLE}")
    op.drop_constraint(op.f("ck_orgs_gps_retention"), "orgs", type_="check")
    op.drop_column("orgs", "gps_retention_days")
