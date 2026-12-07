"""Publish, unpublish and driver changes (#14).

Publishing makes a plan read-only and hands its routes to drivers. A route is in a driver's app
(#15) when: its plan is `published`, the plan's date is today and `routes.driver_id` is that
driver. Changing a published route's driver (allowed until the route starts) moves it from one
app to the other.

    publish:   blocked when the date has passed (org timezone), a route with stops has no
               driver, a driver is on two routes, or a driver is inactive. Violations (late
               beyond grace, over capacity, past the shift) need `accept_violations`.
               Then: empty routes are dropped, routed orders become "assigned", and unserved
               orders are released (back to pending, no plan) for another plan.
    unpublish: only while no route has started (every route "planned", no stop visited).
               The plan is "ready" again and its orders "planned".
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import and_, delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Driver, Order, Org, Plan, PlanUnserved, Route, RouteStop, Vehicle
from app.errors import AppError, field_error
from app.plans import edits


def _day(d: Any) -> str:
    return f"{d:%a} {d.day} {d:%b}"


def _detail(code: str, message: str, route_id: uuid.UUID | None = None) -> dict[str, Any]:
    loc = ["routes", str(route_id)] if route_id else ["plan"]
    return {"loc": loc, "message": message, "type": code}


async def _routes(s: AsyncSession, plan: Plan) -> list[tuple[Route, Vehicle, Driver | None, int]]:
    """The plan's routes with their van, driver and number of stops."""
    count = (
        select(func.count())
        .where(RouteStop.org_id == Route.org_id, RouteStop.route_id == Route.id)
        .scalar_subquery()
    )
    rows = await s.execute(
        select(Route, Vehicle, Driver, count)
        .join(Vehicle, and_(Vehicle.org_id == Route.org_id, Vehicle.id == Route.vehicle_id))
        .outerjoin(Driver, and_(Driver.org_id == Route.org_id, Driver.id == Route.driver_id))
        .where(Route.org_id == plan.org_id, Route.plan_id == plan.id)
        .order_by(Vehicle.registration_number)
    )
    return [(r, v, d, n) for r, v, d, n in rows]


async def blocks(s: AsyncSession, plan: Plan, now: datetime) -> list[dict[str, Any]]:
    """Why the plan can't be published (empty: it can)."""
    out: list[dict[str, Any]] = []
    tz = await edits.org_tz(s, plan.org_id)
    if plan.plan_date < now.astimezone(tz).date():
        out.append(_detail("past_date", f"This plan is for {_day(plan.plan_date)}, which has "
                                        "passed. Plan today's orders in a new plan."))  # fmt: skip
    seen: dict[uuid.UUID, Vehicle] = {}
    for route, van, driver, stops in await _routes(s, plan):
        if not stops:
            continue
        reg = van.registration_number
        if driver is None:
            out.append(_detail("no_driver", f"{reg} has no driver", route.id))
            continue
        if not driver.is_active:
            out.append(_detail("inactive_driver", f"{driver.name} ({reg}) is inactive", route.id))
        if driver.id in seen:
            out.append(_detail("driver_twice", f"{driver.name} is on {seen[driver.id].registration_number} "
                                               f"and {reg}", route.id))  # fmt: skip
        seen[driver.id] = van
    return out


async def violations(s: AsyncSession, plan: Plan) -> list[dict[str, Any]]:
    """What publishing would accept: stops late beyond the grace minutes, routes over capacity
    or back after their shift. Lateness within the grace minutes doesn't count."""
    grace = await s.scalar(select(Org.late_grace_minutes).where(Org.id == plan.org_id)) or 0
    out: list[dict[str, Any]] = []
    for route, van, _driver, _n in await _routes(s, plan):
        reg = van.registration_number
        rows = (
            await s.execute(
                select(
                    RouteStop.planned_arrival_s,
                    Order.time_window_end_s,
                    Order.demand,
                    Order.external_ref,
                )
                .join(Order, and_(Order.org_id == RouteStop.org_id, Order.id == RouteStop.order_id))
                .where(RouteStop.org_id == plan.org_id, RouteStop.route_id == route.id)
                .order_by(RouteStop.sequence)
            )
        ).all()
        load = sum(r[2] for r in rows)
        for arrival, close, _demand, ref in rows:
            if arrival is not None and close is not None and arrival - close > grace * 60:
                late = (arrival - close + 59) // 60
                out.append(_detail("late", f"{ref} on {reg}: {late} min late", route.id))
        if load > van.capacity:
            out.append(_detail("over_capacity", f"{reg}: {load} / {van.capacity} units",
                               route.id))  # fmt: skip
        if route.planned_end_s is not None and route.planned_end_s > van.shift_end_s:
            over = (route.planned_end_s - van.shift_end_s + 59) // 60
            out.append(_detail("over_shift", f"{reg}: back {over} min after the shift ends",
                               route.id))  # fmt: skip
    return out


async def publish(
    s: AsyncSession,
    plan: Plan,
    user_id: uuid.UUID | None,
    now: datetime,
    *,
    accept_violations: bool,
) -> None:  # user_id None: the system (the demo simulator, #20)
    if plan.status == "published":
        raise AppError("This plan is already published", code="conflict", status_code=409)
    edits.require_editable(plan)
    problems = await blocks(s, plan, now)
    if problems:
        n = len(problems)
        raise AppError(
            f"This plan can't be published yet: {n} {'problem' if n == 1 else 'problems'}",
            code="cannot_publish", status_code=409, details=problems,
        )  # fmt: skip
    found = await violations(s, plan)
    if found and not accept_violations:
        n = len(found)
        raise AppError(
            f"{n} {'warning' if n == 1 else 'warnings'}: publish anyway?",
            code="has_violations", status_code=409, details=found,
        )  # fmt: skip

    org = plan.org_id
    in_routes = select(Route.id).where(Route.org_id == org, Route.plan_id == plan.id)
    empty = [r.id for r, _v, _d, n in await _routes(s, plan) if n == 0]
    if empty:
        await s.execute(delete(Route).where(Route.org_id == org, Route.id.in_(empty)))
    routed = select(RouteStop.order_id).where(
        RouteStop.org_id == org, RouteStop.route_id.in_(in_routes)
    )
    assigned = await s.execute(
        update(Order)
        .where(Order.org_id == org, Order.plan_id == plan.id, Order.id.in_(routed))
        .values(status="assigned")
    )
    released = await s.execute(
        update(Order)
        .where(Order.org_id == org, Order.plan_id == plan.id, Order.id.not_in(routed))
        .values(status="pending", plan_id=None)
    )
    await s.execute(
        delete(PlanUnserved).where(PlanUnserved.org_id == org, PlanUnserved.plan_id == plan.id)
    )
    plan.status, plan.published_at, plan.published_by = "published", now, user_id
    await edits.record(s, plan, user_id, "publish", {
        "assigned": assigned.rowcount or 0,
        "released": released.rowcount or 0,
        "droppedRoutes": len(empty),
        "acceptedViolations": [d["type"] for d in found],
    })  # fmt: skip


async def started(s: AsyncSession, plan: Plan) -> list[str]:
    """Registration numbers of the plan's routes that have started."""
    visited = (
        select(RouteStop.route_id)
        .where(RouteStop.org_id == plan.org_id, RouteStop.status != "pending")
        .scalar_subquery()
    )
    rows = await s.scalars(
        select(Vehicle.registration_number)
        .join(Route, and_(Route.org_id == Vehicle.org_id, Route.vehicle_id == Vehicle.id))
        .where(
            Route.org_id == plan.org_id,
            Route.plan_id == plan.id,
            (Route.status != "planned") | Route.started_at.is_not(None) | Route.id.in_(visited),
        )
        .order_by(Vehicle.registration_number)
    )
    return list(rows)


async def unpublish(s: AsyncSession, plan: Plan, user_id: uuid.UUID) -> None:
    if plan.status != "published":
        raise AppError("This plan isn't published", code="conflict", status_code=409)
    going = await started(s, plan)
    if going:
        raise AppError(
            f"{', '.join(going)} {'has' if len(going) == 1 else 'have'} started, so the plan "
            "can't be unpublished",
            code="route_started", status_code=409,
        )  # fmt: skip
    await s.execute(
        update(Order)
        .where(Order.org_id == plan.org_id, Order.plan_id == plan.id, Order.status == "assigned")
        .values(status="planned")
    )
    plan.status, plan.published_at, plan.published_by = "ready", None, None
    await edits.record(s, plan, user_id, "unpublish", {})


async def set_driver(
    s: AsyncSession,
    plan: Plan,
    route_id: uuid.UUID,
    driver_id: uuid.UUID | None,
    user_id: uuid.UUID,
) -> None:
    """Pick a route's driver. Draft (ready) plans: any active driver not on another route, or
    none. Published plans: only until the route starts, and never none."""
    org = plan.org_id
    route = await s.scalar(
        select(Route).where(Route.org_id == org, Route.id == route_id, Route.plan_id == plan.id)
    )
    if route is None:
        raise AppError("route not found in this plan", code="not_found", status_code=404)
    if plan.status == "published":
        if route.status != "planned" or route.started_at is not None or await s.scalar(
            select(func.count()).where(
                RouteStop.org_id == org, RouteStop.route_id == route.id,
                RouteStop.status != "pending",
            )
        ):  # fmt: skip
            raise AppError("This route has started, so its driver can't be changed",
                           code="route_started", status_code=409)  # fmt: skip
        if driver_id is None:
            raise field_error("driverId", "A published route needs a driver")
    elif plan.status != "ready":
        edits.require_editable(plan)
    if driver_id == route.driver_id:
        return
    if driver_id is not None:
        driver = await s.scalar(select(Driver).where(Driver.org_id == org, Driver.id == driver_id))
        if driver is None:
            raise field_error("driverId", "Driver not found", code="validation_error",
                              status_code=422)  # fmt: skip
        if not driver.is_active:
            raise field_error("driverId", f"{driver.name} is inactive")
        other = await s.scalar(
            select(Vehicle.registration_number)
            .join(Route, and_(Route.org_id == Vehicle.org_id, Route.vehicle_id == Vehicle.id))
            .where(Route.org_id == org, Route.plan_id == plan.id, Route.driver_id == driver_id)
        )
        if other is not None:
            raise field_error("driverId", f"{driver.name} is already on {other}")
    before = route.driver_id
    route.driver_id = driver_id
    await s.flush()
    await edits.record(s, plan, user_id, "driver_change", {
        "routeId": str(route.id),
        "from": str(before) if before else None,
        "to": str(driver_id) if driver_id else None,
    })  # fmt: skip
