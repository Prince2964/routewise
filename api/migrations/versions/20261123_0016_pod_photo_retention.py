"""Delivery photo retention (#16 PR 9).

- orgs.pod_photo_retention_days (90 by default, 1 to 3650): photos are deleted this long after
  the delivery.
- pod.photo_deleted_at: when the photo was deleted (its key is cleared then).
- pod_cleanup_orgs(as_of, code_max_age_s): the orgs with photos past their retention, or with
  delivery codes older than code_max_age_s. The daily cleanup runs before any org is known, so
  like fail_stale_jobs (0007) it is SECURITY DEFINER, owned by routewise_auth (BYPASSRLS), with
  only the column privileges it needs. It returns org IDs only; the cleanup itself runs per org
  under RLS.

Revision ID: 0016
Revises: 0015
Create Date: 2026-11-23 23:10:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0016"
down_revision: str | Sequence[str] | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "routewise_app"
AUTH_ROLE = "routewise_auth"
CLEANUP_FN = "pod_cleanup_orgs(as_of timestamptz, code_max_age_s integer)"


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "orgs",
        sa.Column(
            "pod_photo_retention_days", sa.Integer(), server_default=sa.text("90"), nullable=False
        ),
    )
    op.add_column("pod", sa.Column("photo_deleted_at", sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint(
        op.f("ck_orgs_pod_photo_retention"),
        "orgs",
        "pod_photo_retention_days BETWEEN 1 AND 3650",
    )

    op.execute(f"GRANT SELECT (id, pod_photo_retention_days) ON orgs TO {AUTH_ROLE}")
    op.execute(f"GRANT SELECT (org_id, photo_key, captured_at) ON pod TO {AUTH_ROLE}")
    op.execute(f"GRANT SELECT (org_id, created_at) ON delivery_codes TO {AUTH_ROLE}")
    op.execute(
        f"""
        CREATE FUNCTION {CLEANUP_FN} RETURNS TABLE (org_id uuid)
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, pg_temp
        AS $$
            SELECT o.id FROM public.orgs o
            WHERE EXISTS (
                SELECT 1 FROM public.pod p
                WHERE p.org_id = o.id AND p.photo_key IS NOT NULL
                  AND p.captured_at < as_of - make_interval(days => o.pod_photo_retention_days)
            ) OR EXISTS (
                SELECT 1 FROM public.delivery_codes c
                WHERE c.org_id = o.id
                  AND c.created_at < as_of - make_interval(secs => code_max_age_s)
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
    op.execute(f"REVOKE SELECT (org_id, created_at) ON delivery_codes FROM {AUTH_ROLE}")
    op.execute(f"REVOKE SELECT (org_id, photo_key, captured_at) ON pod FROM {AUTH_ROLE}")
    op.execute(f"REVOKE SELECT (id, pod_photo_retention_days) ON orgs FROM {AUTH_ROLE}")
    op.drop_constraint(op.f("ck_orgs_pod_photo_retention"), "orgs", type_="check")
    op.drop_column("pod", "photo_deleted_at")
    op.drop_column("orgs", "pod_photo_retention_days")
