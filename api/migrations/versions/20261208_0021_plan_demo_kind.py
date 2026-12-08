"""Demo plan kinds (#20): plans.demo_kind.

- plans.demo_kind: NULL, or in a demo org "live" (the plans the demo simulator drives; view
  only for visitors) or "practice" (a plan visitors may optimize, edit and publish freely; it
  never reaches a driver's app, the simulator, Live Ops or Analytics).

Revision ID: 0021
Revises: 0020
Create Date: 2026-12-08 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0021"
down_revision: str | Sequence[str] | None = "0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("plans", sa.Column("demo_kind", sa.Text(), nullable=True))
    op.create_check_constraint(
        op.f("ck_plans_demo_kind"), "plans", "demo_kind IN ('live', 'practice')"
    )
    # Published plans in a demo org so far were all made by seed-demo --publish: live.
    op.execute(
        "UPDATE plans SET demo_kind = 'live' FROM orgs "
        "WHERE orgs.id = plans.org_id AND orgs.is_demo AND plans.status = 'published'"
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint(op.f("ck_plans_demo_kind"), "plans", type_="check")
    op.drop_column("plans", "demo_kind")
