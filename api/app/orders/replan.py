"""Orders that need replanning (#80).

When a driver ends a route with stops left (#60), those orders become `carried_over`: plans
only pick up `pending` orders, so they wait for a dispatcher. Failed orders (a stop the driver
visited but couldn't deliver) get the same choice. A dispatcher can:

- **move** them to a delivery date (today or later, org time zone): `pending` with that date
  and no plan, so that day's plan picks them up like any new order;
- **cancel** them (`cancelled`).

Both are all-or-nothing over the selected orders, and each order gets an `order_events` row
(who, when, from which status and date). Logs carry counts only, never personal data.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal
from zoneinfo import ZoneInfo

from sqlalchemy import and_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Driver, Order, OrderEvent, Org, Plan, Route, RouteStop, Vehicle
from app.errors import AppError, field_error
from app.log import get_logger

log = get_logger(__name__)

# Orders a dispatcher can move or cancel here.
REPLANNABLE = ("carried_over", "failed")
# Route stops that left an order to be replanned.
LEFT_STOP_STATUSES = ("not_attempted", "failed")


@dataclass
class LastAttempt:
    """The route an order was on when it was left undelivered."""

    date: date
    plan_id: uuid.UUID
    route_id: uuid.UUID
    vehicle: str | None
    driver: str | None
    stop_status: str


async def last_attempts(
    s: AsyncSession, org_id: uuid.UUID, order_ids: list[uuid.UUID]
) -> dict[uuid.UUID, LastAttempt]:
    """For each order, its latest route stop that ended not attempted or failed."""
    if not order_ids:
        return {}
    rows = await s.execute(
        select(
            RouteStop.order_id, Plan.plan_date, Plan.id, Route.id,
            Vehicle.registration_number, Vehicle.name, Driver.name, RouteStop.status,
        )
        .join(Route, and_(Route.org_id == RouteStop.org_id, Route.id == RouteStop.route_id))
        .join(Plan, and_(Plan.org_id == Route.org_id, Plan.id == Route.plan_id))
        .join(Vehicle, and_(Vehicle.org_id == Route.org_id, Vehicle.id == Route.vehicle_id))
        .outerjoin(Driver, and_(Driver.org_id == Route.org_id, Driver.id == Route.driver_id))
        .where(
            RouteStop.org_id == org_id,
            RouteStop.order_id.in_(order_ids),
            RouteStop.status.in_(LEFT_STOP_STATUSES),
        )
        .order_by(RouteStop.order_id, Plan.plan_date.desc(), RouteStop.created_at.desc())
        .distinct(RouteStop.order_id)
    )  # fmt: skip
    return {
        oid: LastAttempt(day, plan, route, reg or name, driver, st)
        for oid, day, plan, route, reg, name, driver, st in rows
    }


@dataclass
class OnRoute:
    """The route an order is on in its current plan."""

    plan_id: uuid.UUID
    date: date
    route_id: uuid.UUID
    vehicle: str | None
    driver: str | None


async def current_routes(
    s: AsyncSession, org_id: uuid.UUID, order_ids: list[uuid.UUID]
) -> dict[uuid.UUID, OnRoute]:
    """For each order with a plan, the route it's on in that plan (none if it's unserved)."""
    if not order_ids:
        return {}
    rows = await s.execute(
        select(
            RouteStop.order_id, Plan.id, Plan.plan_date, Route.id,
            Vehicle.registration_number, Vehicle.name, Driver.name,
        )
        .join(Route, and_(Route.org_id == RouteStop.org_id, Route.id == RouteStop.route_id))
        .join(Plan, and_(Plan.org_id == Route.org_id, Plan.id == Route.plan_id))
        .join(Order, and_(Order.org_id == RouteStop.org_id, Order.id == RouteStop.order_id,
                          Order.plan_id == Plan.id))
        .join(Vehicle, and_(Vehicle.org_id == Route.org_id, Vehicle.id == Route.vehicle_id))
        .outerjoin(Driver, and_(Driver.org_id == Route.org_id, Driver.id == Route.driver_id))
        .where(RouteStop.org_id == org_id, RouteStop.order_id.in_(order_ids))
    )  # fmt: skip
    return {
        oid: OnRoute(plan, day, route, reg or name, driver)
        for oid, plan, day, route, reg, name, driver in rows
    }


async def org_today(s: AsyncSession, org_id: uuid.UUID, now: datetime) -> date:
    tz = await s.scalar(select(Org.timezone).where(Org.id == org_id))
    return now.astimezone(ZoneInfo(tz or "Asia/Kolkata")).date()


async def change(
    s: AsyncSession,
    *,
    org_id: uuid.UUID,
    user_id: uuid.UUID | None,
    order_ids: list[uuid.UUID],
    kind: Literal["replanned", "cancelled"],
    to_date: date | None,
    now: datetime,
) -> int:
    """Move (`replanned`, to `to_date`) or cancel the orders. All or nothing: 404 if one isn't
    there, 409 `orders_changed` if one isn't carried over or failed any more."""
    ids = list(dict.fromkeys(order_ids))
    if kind == "replanned":
        assert to_date is not None
        if to_date < await org_today(s, org_id, now):
            raise field_error(
                "deliveryDate", "Pick today or a later date", code="validation_error",
                status_code=422,
            )  # fmt: skip
    orders = list(
        await s.scalars(
            select(Order)
            .where(Order.org_id == org_id, Order.id.in_(ids))
            .order_by(Order.id)
            .with_for_update()
        )
    )
    if len(orders) != len(ids):
        raise AppError("Order not found", code="not_found", status_code=404)
    stale = [o for o in orders if o.status not in REPLANNABLE]
    if stale:
        raise AppError(
            f"{len(stale)} of these orders changed since you looked (another dispatcher, or a "
            "late update from a driver). Reload and try again.",
            code="orders_changed",
            status_code=409,
        )
    s.add_all(
        OrderEvent(
            org_id=org_id,
            order_id=o.id,
            user_id=user_id,
            kind=kind,
            from_status=o.status,
            from_date=o.delivery_date,
            to_date=to_date,
        )
        for o in orders
    )
    values: dict[str, object] = (
        {"status": "pending", "plan_id": None, "delivery_date": to_date}
        if kind == "replanned"
        else {"status": "cancelled"}
    )
    await s.execute(
        update(Order)
        .where(Order.org_id == org_id, Order.id.in_(ids))
        .values(**values)
        .execution_options(synchronize_session=False)
    )
    await s.flush()
    log.info(f"orders {kind}", count=len(ids), to_date=to_date.isoformat() if to_date else None)
    return len(ids)
