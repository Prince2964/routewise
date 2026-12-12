"""Visitor driver sessions on the public demo (#146).

- plans.demo_kind may also be "visitor": the day's plan holding the routes of people trying the
  driver app ("Try the driver app"). It reaches those visitors' apps, but never the simulator
  or Analytics.
- demo_driver_org(): the demo org ("demo-logistics", is_demo) for the public endpoint that
  starts a visitor session, which has no login and so no org yet. SECURITY DEFINER, owned by
  routewise_auth (BYPASSRLS) like tracking_link_find (0018), returning the org's ID only.

Revision ID: 0022
Revises: 0021
Create Date: 2026-12-13 02:00:00.000000

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0022"
down_revision: str | Sequence[str] | None = "0021"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "routewise_app"
AUTH_ROLE = "routewise_auth"
FIND_FN = "demo_driver_org()"
DEMO_SLUG = "demo-logistics"  # app.demo.SLUG (migrations never import the app)


def upgrade() -> None:
    """Upgrade schema."""
    op.drop_constraint(op.f("ck_plans_demo_kind"), "plans", type_="check")
    op.create_check_constraint(
        op.f("ck_plans_demo_kind"), "plans", "demo_kind IN ('live', 'practice', 'visitor')"
    )

    op.execute(f"GRANT SELECT (id, slug, is_demo) ON orgs TO {AUTH_ROLE}")
    op.execute(
        f"""
        CREATE FUNCTION {FIND_FN}
        RETURNS uuid
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, pg_temp
        AS $$
            SELECT o.id FROM public.orgs o WHERE o.slug = '{DEMO_SLUG}' AND o.is_demo
        $$
        """
    )
    op.execute(f"ALTER FUNCTION {FIND_FN} OWNER TO {AUTH_ROLE}")
    op.execute(f"REVOKE ALL ON FUNCTION {FIND_FN} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {FIND_FN} TO {APP_ROLE}")


def downgrade() -> None:
    """Downgrade schema."""
    op.execute(f"DROP FUNCTION {FIND_FN}")
    op.execute("UPDATE plans SET demo_kind = 'practice' WHERE demo_kind = 'visitor'")
    op.drop_constraint(op.f("ck_plans_demo_kind"), "plans", type_="check")
    op.create_check_constraint(
        op.f("ck_plans_demo_kind"), "plans", "demo_kind IN ('live', 'practice')"
    )
