"""orgs.is_demo: an org of invented data, the only place demo login works (#15).

Demo login (a fixed code for one configured phone, for Google Play review) logs in only when
that phone's driver belongs to an org with is_demo = true. `seed-demo` sets it on its org.

Revision ID: 0013
Revises: 0012
Create Date: 2026-11-22

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0013"
down_revision: str | Sequence[str] | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "orgs", sa.Column("is_demo", sa.Boolean(), server_default=sa.text("false"), nullable=False)
    )


def downgrade() -> None:
    op.drop_column("orgs", "is_demo")
