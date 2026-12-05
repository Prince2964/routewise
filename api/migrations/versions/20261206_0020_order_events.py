"""Order events (#80): who moved or cancelled an order that needed replanning, and when.

- order_events: one row per action on an order (kind replanned / cancelled), with the status
  and delivery date it had, the new date (replanned) and the user. IDs, dates and statuses
  only, never personal data. Tenant table, RLS. Rows go with their order (CASCADE); the user
  becomes NULL if the user is deleted.

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-06 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0020"
down_revision: str | Sequence[str] | None = "0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "routewise_app"
ORG = "(SELECT app_current_org_id())"


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "order_events",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("order_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("from_status", sa.Text(), nullable=False),
        sa.Column("from_date", sa.Date(), nullable=False),
        sa.Column("to_date", sa.Date(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("kind IN ('replanned', 'cancelled')", name=op.f("ck_order_events_kind")),
        sa.ForeignKeyConstraint(
            ["org_id", "order_id"],
            ["orders.org_id", "orders.id"],
            name=op.f("fk_order_events_org_id_order_id_orders"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["org_id", "user_id"],
            ["users.org_id", "users.id"],
            name=op.f("fk_order_events_org_id_user_id_users"),
            ondelete="SET NULL (user_id)",
        ),
        sa.ForeignKeyConstraint(["org_id"], ["orgs.id"], name=op.f("fk_order_events_org_id_orgs")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_order_events")),
    )
    op.create_index(
        "ix_order_events_org_id_order_id", "order_events", ["org_id", "order_id"], unique=False
    )
    op.create_index("ix_order_events_order_id", "order_events", ["order_id"], unique=False)
    op.create_index("ix_order_events_user_id", "order_events", ["user_id"], unique=False)
    op.execute("ALTER TABLE order_events ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE order_events FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY tenant_isolation ON order_events "
        f"USING (org_id = {ORG}) WITH CHECK (org_id = {ORG})"
    )
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON order_events TO {APP_ROLE}")


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table("order_events")
