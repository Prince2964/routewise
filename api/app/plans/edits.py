"""Manual edits to an optimized plan (#14): move, undo, recalculate, version, audit.

Every change runs in the request's transaction with the plan row locked (`lock_plan`), checks
the version the client saw (optimistic locking: a stale one gets 409 `plan_changed`), bumps
it, and records a `plan_events` row (who, what, when: IDs only, never personal data).

One operation covers every edit: move an order to (route, index), or to no route (unserved).
Changed routes are recalculated from OSRM `/route` legs (straight lines if OSRM is down) with
`routewise_optimizer.schedule`, which uses the solver's timing rules. Violations (late, over
capacity, past the shift) are allowed and reported, never refused.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from geoalchemy2 import Geometry
from routewise_optimizer.matrix_builder import LatLng as MLatLng
from routewise_optimizer.matrix_builder import build_route_path
from routewise_optimizer.schedule import StopIn, schedule
from sqlalchemy import and_, cast, delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    Address,
    Depot,
    Order,
    Org,
    Plan,
    PlanEvent,
    PlanUnserved,
    Route,
    RouteStop,
    User,
    Vehicle,
)
from app.errors import AppError
from app.plans import build

UNDO_DEPTH = 20
OSRM_TIMEOUT_S = 10.0
# Events after which earlier edits can no longer be undone.
RESETS = ("optimize", "publish", "unpublish")


def plan_changed(message: str) -> AppError:
    return AppError(message, code="plan_changed", status_code=409)


async def _org_tz(s: AsyncSession, org_id: uuid.UUID) -> ZoneInfo:
    tz = await s.scalar(select(Org.timezone).where(Org.id == org_id))
    try:
        return ZoneInfo(tz or "Asia/Kolkata")
    except (KeyError, ValueError):
        return ZoneInfo("Asia/Kolkata")


async def user_name(s: AsyncSession, org_id: uuid.UUID, user_id: uuid.UUID | None) -> str | None:
    if user_id is None:
        return None
    return await s.scalar(select(User.name).where(User.org_id == org_id, User.id == user_id))


async def lock_plan(s: AsyncSession, org_id: uuid.UUID, plan_id: uuid.UUID, version: int) -> Plan:
    """The plan, locked for this transaction, if `version` is still current."""
    plan = await s.scalar(
        select(Plan).where(Plan.org_id == org_id, Plan.id == plan_id).with_for_update()
    )
    if plan is None:
        raise AppError("plan not found", code="not_found", status_code=404)
    if plan.version != version:
        last = await s.scalar(
            select(PlanEvent)
            .where(PlanEvent.org_id == org_id, PlanEvent.plan_id == plan_id)
            .order_by(PlanEvent.version.desc())
            .limit(1)
        )
        who = await user_name(s, org_id, last.user_id) if last else None
        if last is not None:
            at = last.created_at.astimezone(await _org_tz(s, org_id)).strftime("%H:%M")
            by = who or "The optimizer"
            raise plan_changed(f"{by} changed this plan at {at}. Reload to see the latest version.")
        raise plan_changed("This plan has changed. Reload to see the latest version.")
    return plan


def require_editable(plan: Plan) -> None:
    if plan.status == "published":
        raise AppError("This plan is published and can't be edited", code="conflict",
                       status_code=409)  # fmt: skip
    if plan.status == "optimizing":
        raise AppError("This plan is being optimized. Wait for it to finish", code="conflict",
                       status_code=409)  # fmt: skip
    if plan.status != "ready":
        raise AppError("Optimize the plan before editing it", code="conflict", status_code=409)


async def record(
    s: AsyncSession, plan: Plan, user_id: uuid.UUID | None, kind: str, detail: dict[str, Any]
) -> PlanEvent:
    """Bump the plan's version and record what happened."""
    plan.version += 1
    event = PlanEvent(org_id=plan.org_id, plan_id=plan.id, user_id=user_id, kind=kind,
                      version=plan.version, detail=detail)  # fmt: skip
    s.add(event)
    await s.flush()
    return event


# --------------------------------------------------------------------------- moving


@dataclass(frozen=True)
class Place:
    route_id: uuid.UUID | None  # None: not on a route
    index: int | None  # 0-based position on the route
    reason: str | None  # its plan_unserved reason when not on a route (None: no row)

    def as_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "routeId": str(self.route_id) if self.route_id else None,
            "index": self.index,
        }
        if self.route_id is None:
            out["reason"] = self.reason
        return out


async def _route_orders(s: AsyncSession, org_id: uuid.UUID, route_id: uuid.UUID) -> list[uuid.UUID]:
    return list(
        await s.scalars(
            select(RouteStop.order_id)
            .where(RouteStop.org_id == org_id, RouteStop.route_id == route_id)
            .order_by(RouteStop.sequence)
        )
    )


async def locate(s: AsyncSession, plan: Plan, order_id: uuid.UUID) -> Place:
    org = plan.org_id
    in_plan = await s.scalar(
        select(Order.id).where(Order.org_id == org, Order.id == order_id, Order.plan_id == plan.id)
    )
    if in_plan is None:
        raise AppError("order not found in this plan", code="not_found", status_code=404)
    route_id = await s.scalar(
        select(RouteStop.route_id)
        .join(Route, and_(Route.org_id == RouteStop.org_id, Route.id == RouteStop.route_id))
        .where(RouteStop.org_id == org, RouteStop.order_id == order_id, Route.plan_id == plan.id)
    )
    if route_id is not None:
        return Place(route_id, (await _route_orders(s, org, route_id)).index(order_id), None)
    reason = await s.scalar(
        select(PlanUnserved.reason).where(
            PlanUnserved.org_id == org,
            PlanUnserved.plan_id == plan.id,
            PlanUnserved.order_id == order_id,
        )
    )
    return Place(None, None, reason)


async def _set_route_orders(
    s: AsyncSession, org_id: uuid.UUID, route_id: uuid.UUID, order_ids: list[uuid.UUID]
) -> None:
    """Make the route's stops exactly `order_ids`, in that order (times come later)."""
    existing = {
        st.order_id: st
        for st in await s.scalars(
            select(RouteStop).where(RouteStop.org_id == org_id, RouteStop.route_id == route_id)
        )
    }
    for oid, st in existing.items():
        if oid not in order_ids:
            await s.delete(st)
    await s.flush()
    for seq, oid in enumerate(order_ids, start=1):
        if oid in existing:
            existing[oid].sequence = seq
        else:
            s.add(RouteStop(org_id=org_id, route_id=route_id, order_id=oid, sequence=seq))
    await s.flush()


async def move(
    s: AsyncSession,
    plan: Plan,
    order_id: uuid.UUID,
    to_route_id: uuid.UUID | None,
    to_index: int,
    *,
    unserved_reason: str | None = "removed",
) -> tuple[Place, Place, set[uuid.UUID]] | None:
    """Move an order; returns (from, to, changed route ids), or None if nothing changes.
    `unserved_reason`: the plan_unserved reason when it leaves its route (None: no row)."""
    org = plan.org_id
    src = await locate(s, plan, order_id)
    if to_route_id is not None:
        target = await s.scalar(
            select(Route.id).where(
                Route.org_id == org, Route.id == to_route_id, Route.plan_id == plan.id
            )
        )
        if target is None:
            raise AppError("route not found in this plan", code="not_found", status_code=404)
    if to_route_id is None and src.route_id is None:
        return None

    changed: set[uuid.UUID] = set()
    if src.route_id is not None:
        orders = await _route_orders(s, org, src.route_id)
        orders.remove(order_id)
        if to_route_id == src.route_id:
            index = min(to_index, len(orders))
            if index == src.index:
                return None
            orders.insert(index, order_id)
            await _set_route_orders(s, org, src.route_id, orders)
            return src, Place(src.route_id, index, None), {src.route_id}
        await _set_route_orders(s, org, src.route_id, orders)
        changed.add(src.route_id)
    else:
        await s.execute(
            delete(PlanUnserved).where(
                PlanUnserved.org_id == org,
                PlanUnserved.plan_id == plan.id,
                PlanUnserved.order_id == order_id,
            )
        )

    if to_route_id is None:
        if unserved_reason is not None:
            s.add(PlanUnserved(org_id=org, plan_id=plan.id, order_id=order_id,
                               reason=unserved_reason))  # fmt: skip
        status, dst = "pending", Place(None, None, unserved_reason)
    else:
        orders = await _route_orders(s, org, to_route_id)
        index = min(to_index, len(orders))
        orders.insert(index, order_id)
        await _set_route_orders(s, org, to_route_id, orders)
        changed.add(to_route_id)
        status, dst = "planned", Place(to_route_id, index, None)
    await s.execute(
        update(Order).where(Order.org_id == org, Order.id == order_id).values(status=status)
    )
    await s.flush()
    return src, dst, changed


# --------------------------------------------------------------------------- recalculating


async def recalculate(
    s: AsyncSession,
    plan: Plan,
    route_ids: set[uuid.UUID],
    osrm_url: str | None,
    fetch: Callable[..., Any] | None = None,
) -> None:
    """New times, km, load and road line for `route_ids`, then the plan's totals."""
    org = plan.org_id
    dg = cast(Depot.location, Geometry)
    depot = (
        await s.execute(
            select(func.ST_Y(dg), func.ST_X(dg)).where(
                Depot.org_id == org, Depot.id == plan.depot_id
            )
        )
    ).one()
    g = cast(Address.location, Geometry)
    for route_id in route_ids:
        route, vehicle = (
            await s.execute(
                select(Route, Vehicle)
                .join(Vehicle, and_(Vehicle.org_id == Route.org_id, Vehicle.id == Route.vehicle_id))
                .where(Route.org_id == org, Route.id == route_id)
            )
        ).one()
        rows = (
            await s.execute(
                select(RouteStop, Order, func.ST_Y(g), func.ST_X(g))
                .join(Order, and_(Order.org_id == RouteStop.org_id, Order.id == RouteStop.order_id))
                .join(Address, and_(Address.org_id == Order.org_id, Address.id == Order.address_id))
                .where(RouteStop.org_id == org, RouteStop.route_id == route_id)
                .order_by(RouteStop.sequence)
            )
        ).all()
        if not rows:
            route.planned_distance_m = route.planned_duration_s = 0
            route.planned_start_s = route.planned_end_s = None
            route.path, route.path_source = None, None
            continue
        points = [MLatLng(*depot), *(MLatLng(lat, lng) for _, _, lat, lng in rows), MLatLng(*depot)]
        path = await asyncio.to_thread(
            build_route_path, points, osrm_url, fetch=fetch, timeout_s=OSRM_TIMEOUT_S
        )
        stops = [
            StopIn(
                service_s=build.service_s(o.service_time_s, plan.default_service_s),
                demand=o.demand,
                window=(o.time_window_start_s, o.time_window_end_s)
                if o.time_window_start_s is not None and o.time_window_end_s is not None
                else None,
            )
            for _, o, _, _ in rows
        ]
        sch = schedule(path.legs, stops, capacity=vehicle.capacity,
                       shift=(vehicle.shift_start_s, vehicle.shift_end_s))  # fmt: skip
        for (st, _, _, _), t in zip(rows, sch.stops, strict=True):
            st.planned_arrival_s, st.planned_departure_s = t.arrival_s, t.departure_s
        route.planned_distance_m, route.planned_duration_s = sch.distance_m, sch.duration_s
        route.planned_start_s, route.planned_end_s = sch.start_s, sch.end_s
        route.path = _linestring(path.points)
        route.path_source = path.source
    await s.flush()

    totals = (
        await s.execute(
            select(
                func.coalesce(func.sum(Route.planned_distance_m), 0),
                func.coalesce(func.sum(Route.planned_duration_s), 0),
                func.count().filter(Route.path_source == "straight"),
            ).where(Route.org_id == org, Route.plan_id == plan.id)
        )
    ).one()
    plan.total_distance_m, plan.total_duration_s = int(totals[0]), int(totals[1])
    codes = {w["code"] for w in plan.warnings}
    if totals[2] and not codes & {"straight_line", "approximate_lines"}:
        plan.warnings = [
            {"code": "approximate_lines", "level": "high",
             "message": "Approximate route lines (road data unavailable)"},
            *plan.warnings,
        ]  # fmt: skip


def _linestring(points: list[MLatLng]) -> str | None:
    if len(points) < 2:
        return None
    return "SRID=4326;LINESTRING(" + ", ".join(f"{p.lng} {p.lat}" for p in points) + ")"


# --------------------------------------------------------------------------- edit + undo


async def edit(
    s: AsyncSession,
    plan: Plan,
    user_id: uuid.UUID,
    order_id: uuid.UUID,
    to_route_id: uuid.UUID | None,
    to_index: int,
    osrm_url: str | None,
    fetch: Callable[..., Any] | None = None,
) -> bool:
    """Apply one move and record it. False when it changes nothing (no new version)."""
    require_editable(plan)
    moved = await move(s, plan, order_id, to_route_id, to_index)
    if moved is None:
        return False
    src, dst, changed = moved
    await _lock_routes(s, plan, changed)
    await recalculate(s, plan, changed, osrm_url, fetch)
    await record(s, plan, user_id, "edit",
                 {"orderId": str(order_id), "from": src.as_json(), "to": dst.as_json()})  # fmt: skip
    return True


async def _lock_routes(s: AsyncSession, plan: Plan, route_ids: set[uuid.UUID]) -> None:
    if route_ids:
        await s.execute(
            update(Route)
            .where(Route.org_id == plan.org_id, Route.id.in_(route_ids))
            .values(locked=True)
        )


@dataclass(frozen=True)
class UndoState:
    event: PlanEvent | None  # the edit an undo would reverse
    possible: bool
    message: str | None


async def undo_state(s: AsyncSession, plan: Plan, user_id: uuid.UUID) -> UndoState:
    """What undo would do for this user: only their own latest edit since the last optimize
    (or publish), at most UNDO_DEPTH back."""
    org = plan.org_id
    reset = (
        await s.scalar(
            select(func.max(PlanEvent.version)).where(
                PlanEvent.org_id == org, PlanEvent.plan_id == plan.id, PlanEvent.kind.in_(RESETS)
            )
        )
        or 0
    )
    since = (PlanEvent.org_id == org) & (PlanEvent.plan_id == plan.id) & (PlanEvent.version > reset)
    latest = await s.scalar(
        select(PlanEvent)
        .where(since, PlanEvent.kind == "edit", PlanEvent.undone_at.is_(None))
        .order_by(PlanEvent.version.desc())
        .limit(1)
    )
    if plan.status != "ready" or latest is None:
        return UndoState(None, False, "Nothing to undo")
    if latest.user_id != user_id:
        who = await user_name(s, org, latest.user_id) or "someone else"
        return UndoState(latest, False, f"Latest change was by {who} — you can't undo it")
    undone = (
        await s.scalar(
            select(func.count()).where(
                since, PlanEvent.kind == "edit", PlanEvent.undone_at.is_not(None)
            )
        )
        or 0
    )
    if undone >= UNDO_DEPTH:
        return UndoState(latest, False, f"You can undo up to {UNDO_DEPTH} edits")
    return UndoState(latest, True, None)


async def undo(
    s: AsyncSession,
    plan: Plan,
    user_id: uuid.UUID,
    now: datetime,
    osrm_url: str | None,
    fetch: Callable[..., Any] | None = None,
) -> None:
    require_editable(plan)
    state = await undo_state(s, plan, user_id)
    if not state.possible or state.event is None:
        raise AppError(state.message or "Nothing to undo", code="cannot_undo", status_code=409)
    event = state.event
    order_id = uuid.UUID(event.detail["orderId"])
    src, dst = event.detail["from"], event.detail["to"]
    here = await locate(s, plan, order_id)
    if (str(here.route_id) if here.route_id else None) != dst["routeId"]:
        raise AppError("This edit can't be undone: the stop has moved since",
                       code="cannot_undo", status_code=409)  # fmt: skip
    back = uuid.UUID(src["routeId"]) if src["routeId"] else None
    moved = await move(s, plan, order_id, back, src["index"] or 0,
                       unserved_reason=src.get("reason"))  # fmt: skip
    changed = moved[2] if moved else set()
    await recalculate(s, plan, changed, osrm_url, fetch)
    event.undone_at = now
    await record(s, plan, user_id, "undo", {"eventId": str(event.id), "orderId": str(order_id)})
