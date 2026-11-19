"""Stale-job sweep v2 (#12 follow-up): queued jobs only when no worker is alive.

fail_stale_jobs(p_stale_s, p_fail_queued):
- running jobs: failed when their own heartbeat (or start time) is older than p_stale_s;
- queued jobs: failed when older than p_stale_s AND p_fail_queued is true. The app passes
  true only when no worker has written its Redis heartbeat for p_stale_s, so jobs waiting
  behind a busy worker are never failed.
Same SECURITY DEFINER rules as before (ADR 0001): owned by routewise_auth, column privileges
only, EXECUTE for routewise_app only.

Revision ID: 0008
Revises: 0007
Create Date: 2026-11-19 18:00:00.000000

"""

from collections.abc import Sequence

from alembic import op

revision: str = "0008"
down_revision: str | Sequence[str] | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "routewise_app"
AUTH_ROLE = "routewise_auth"
OLD_FN = "fail_stale_jobs(p_stale_s integer)"
NEW_FN = "fail_stale_jobs(p_stale_s integer, p_fail_queued boolean)"

PLAN_ERROR = "'The optimization stopped (worker stopped). Run it again.'"


def _create(signature: str, job_filter: str) -> None:
    op.execute(
        f"""
        CREATE FUNCTION {signature} RETURNS integer
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, pg_temp
        AS $$
        DECLARE
            n integer;
        BEGIN
            WITH stale AS (
                UPDATE public.jobs
                SET status = 'failed', error = 'worker stopped', finished_at = now()
                WHERE {job_filter}
                RETURNING plan_id
            ), plans AS (
                UPDATE public.plans
                SET status = 'failed', error = {PLAN_ERROR}
                WHERE id IN (SELECT plan_id FROM stale) AND status = 'optimizing'
                RETURNING id
            )
            SELECT count(*) INTO n FROM stale;
            RETURN n;
        END
        $$
        """
    )
    op.execute(f"ALTER FUNCTION {signature} OWNER TO {AUTH_ROLE}")
    op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO {APP_ROLE}")


def upgrade() -> None:
    op.execute(f"DROP FUNCTION {OLD_FN}")
    op.execute(f"GRANT SELECT (started_at) ON jobs TO {AUTH_ROLE}")
    _create(
        NEW_FN,
        "(status = 'running' AND coalesce(heartbeat_at, started_at, created_at) "
        "< now() - make_interval(secs => p_stale_s)) "
        "OR (p_fail_queued AND status = 'queued' "
        "AND created_at < now() - make_interval(secs => p_stale_s))",
    )


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {NEW_FN}")
    op.execute(f"REVOKE SELECT (started_at) ON jobs FROM {AUTH_ROLE}")
    _create(
        OLD_FN,
        "status IN ('queued', 'running') "
        "AND coalesce(heartbeat_at, created_at) < now() - make_interval(secs => p_stale_s)",
    )
