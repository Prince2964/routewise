"""End of route (#60).

- route_stops.status gains `not_attempted`: the route ended before the driver got to the stop.
- orders.status gains `carried_over`: its route ended without a visit. It waits for a
  dispatcher to replan it; plans only pick up `pending` orders, so none takes it on its own.
- driver_actions.kind gains `complete_route` (the app's "End route", idempotent like the rest).

Revision ID: 0017
Revises: 0016
Create Date: 2026-11-24 10:00:00.000000

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0017"
down_revision: str | Sequence[str] | None = "0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_ORDER = (
    "'pending', 'planned', 'assigned', 'out_for_delivery', 'delivered', 'failed', 'cancelled'"
)
NEW_ORDER = f"{OLD_ORDER}, 'carried_over'"
OLD_STOP = "'pending', 'arrived', 'delivered', 'failed', 'skipped'"
NEW_STOP = f"{OLD_STOP}, 'not_attempted'"
OLD_KIND = "'start_route', 'complete_stop'"
NEW_KIND = f"{OLD_KIND}, 'complete_route'"


def _check(table: str, column: str, values: str) -> None:
    name = op.f(f"ck_{table}_{column}")
    op.drop_constraint(name, table, type_="check")
    op.create_check_constraint(name, table, f"{column} IN ({values})")


def upgrade() -> None:
    """Upgrade schema."""
    _check("orders", "status", NEW_ORDER)
    _check("route_stops", "status", NEW_STOP)
    _check("driver_actions", "kind", NEW_KIND)


def downgrade() -> None:
    """Downgrade schema."""
    op.execute("UPDATE orders SET status = 'out_for_delivery' WHERE status = 'carried_over'")
    op.execute("UPDATE route_stops SET status = 'pending' WHERE status = 'not_attempted'")
    op.execute("DELETE FROM driver_actions WHERE kind = 'complete_route'")
    _check("orders", "status", OLD_ORDER)
    _check("route_stops", "status", OLD_STOP)
    _check("driver_actions", "kind", OLD_KIND)
