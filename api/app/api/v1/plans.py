"""Plans and optimization (#12). Console roles; drivers get 403.

    POST   /v1/plans                    create a draft plan for a date and depot
    GET    /v1/plans?date=              list
    GET    /v1/plans/{id}               routes with stops, unserved orders, warnings, last job
    DELETE /v1/plans/{id}               delete a draft (its orders become unplanned again)
    POST   /v1/plans/{id}/optimize      202 + job; 409 if a run is active or it's published
    POST   /v1/plans/{id}/edits         move one order (#14): reorder, other route, unserve
    POST   /v1/plans/{id}/undo          undo your own latest edit
    POST   /v1/plans/{id}/publish       read-only, orders assigned, routes to drivers' apps
    POST   /v1/plans/{id}/unpublish     back to ready, only before any route starts
    PUT    /v1/plans/{id}/routes/{rid}/driver   pick a route's driver
    GET    /v1/plans/{id}/events        who changed the plan, how and when
    GET    /v1/jobs/{id}                status, stage, progress, result or error
    GET    /v1/plans/{id}/progress      drivers' progress only (#17), with an ETag

Edits and undo send the plan `version` they saw; a stale one gets 409 `plan_changed` (see
app/plans/edits.py).

Optimizing re-syncs the plan with the date's unplanned orders first (orders imported after the
plan was created), unless it's published. One active job per plan is enforced by the database
(uq_jobs_plan_id_active); stale jobs ("worker stopped") are failed before that check.
"""

from __future__ import annotations

import hashlib
import json
import math
import uuid
from datetime import date, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, Response, status
from fastapi.responses import JSONResponse
from geoalchemy2 import Geometry
from sqlalchemy import and_, cast, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.driver import matches as if_none_match
from app.auth.deps import TenantSession, require_role
from app.auth.ratelimit import RateLimiter
from app.auth.tokens import AccessClaims
from app.db.models import (
    Address,
    Depot,
    Driver,
    Job,
    Order,
    Org,
    Plan,
    PlanEvent,
    PlanUnserved,
    Pod,
    Route,
    RouteStop,
    User,
    Vehicle,
)
from app.deps import get_resources, set_org
from app.driver.actions import DONE_STOP_STATUSES
from app.errors import AppError, field_error
from app.log import get_logger
from app.orders.address import area_of
from app.plans import demo_access, edits, polyline, publish
from app.plans.runner import fail_stale_jobs, plan_vehicles, sync_orders, workers_alive
from app.schemas import (
    DepotRef,
    DriverRef,
    JobOut,
    LatLng,
    OptimizeIn,
    PlanChange,
    PlanCreate,
    PlanDetail,
    PlanEditIn,
    PlanEventOut,
    PlanProgress,
    PlanRouteOut,
    PlanSavings,
    PlanSummary,
    PlanUndo,
    PlanVersionIn,
    PlanViolations,
    PlanWarning,
    PodPhotoLink,
    PublishIn,
    RouteDriverIn,
    RouteProgress,
    RouteStopOut,
    StopProgress,
    UnservedOut,
    UserRef,
    VehicleSummary,
)

router = APIRouter(tags=["plans"])
log = get_logger(__name__)
Console = Annotated[AccessClaims, Depends(require_role("org_admin", "dispatcher"))]


def not_found(what: str) -> AppError:
    return AppError(f"{what} not found", code="not_found", status_code=404)


def conflict(message: str) -> AppError:
    return AppError(message, code="conflict", status_code=409)


async def _plan(s: AsyncSession, org_id: uuid.UUID, plan_id: uuid.UUID) -> Plan:
    plan = await s.scalar(select(Plan).where(Plan.org_id == org_id, Plan.id == plan_id))
    if plan is None:
        raise not_found("plan")
    return plan


def job_out(j: Job) -> JobOut:
    return JobOut.model_validate(j, from_attributes=True)


def savings(
    plan: Plan, served: int, vans: int, cost_per_km_paise: int, cost_per_vehicle_day_paise: int
) -> PlanSavings | None:
    """The plan vs the nearest-neighbour baseline. None when there's no baseline, or when the
    plan served fewer stops (fewer km would then just mean less work done)."""
    base, total = plan.baseline_distance_m, plan.total_distance_m
    if not base or total is None or plan.baseline_served is None or served < plan.baseline_served:
        return None
    saved = base - total
    vans_saved = (plan.baseline_vehicles - vans) if plan.baseline_vehicles is not None else 0
    return PlanSavings(
        baseline_distance_m=base,
        distance_m=saved,
        percent=round(100 * saved / base, 1),
        rupees_paise=round(saved / 1000 * cost_per_km_paise)
        + vans_saved * cost_per_vehicle_day_paise,
        extra_stops=served - plan.baseline_served,
        vans_saved=vans_saved,
    )


async def _summary(s: AsyncSession, plan: Plan, role: str) -> PlanSummary:
    depot = await s.scalar(
        select(Depot).where(Depot.org_id == plan.org_id, Depot.id == plan.depot_id)
    )
    dg = cast(Depot.location, Geometry)
    depot_point = (
        await s.execute(select(func.ST_Y(dg), func.ST_X(dg)).where(Depot.id == plan.depot_id))
    ).first()
    cost, van_cost, grace, is_demo = (
        await s.execute(
            select(
                Org.cost_per_km_paise,
                Org.cost_per_vehicle_day_paise,
                Org.late_grace_minutes,
                Org.is_demo,
            ).where(Org.id == plan.org_id)
        )
    ).one()
    served = (
        await s.scalar(
            select(func.count())
            .select_from(RouteStop)
            .join(Route, and_(Route.org_id == RouteStop.org_id, Route.id == RouteStop.route_id))
            .where(RouteStop.org_id == plan.org_id, Route.plan_id == plan.id)
        )
        or 0
    )
    orders = await s.scalar(
        select(func.count()).where(Order.org_id == plan.org_id, Order.plan_id == plan.id)
    )
    routes = await s.scalar(
        select(func.count()).where(Route.org_id == plan.org_id, Route.plan_id == plan.id)
    )
    unserved = await s.scalar(
        select(func.count()).where(
            PlanUnserved.org_id == plan.org_id, PlanUnserved.plan_id == plan.id
        )
    )
    publisher = await edits.user_name(s, plan.org_id, plan.published_by)
    return PlanSummary(
        id=plan.id, date=plan.plan_date,
        depot=DepotRef(id=plan.depot_id, name=depot.name if depot else "?"),
        depot_location=LatLng(lat=depot_point[0], lng=depot_point[1]) if depot_point else None,
        name=plan.name, status=plan.status, error=plan.error, orders=orders or 0,
        routes=routes or 0, served=served, unserved=unserved or 0,
        total_distance_m=plan.total_distance_m,
        total_duration_s=plan.total_duration_s, matrix_source=plan.matrix_source,
        warnings=[PlanWarning(**w) for w in plan.warnings], optimized_at=plan.optimized_at,
        created_at=plan.created_at, baseline_distance_m=plan.baseline_distance_m,
        baseline_served=plan.baseline_served, baseline_vehicles=plan.baseline_vehicles,
        savings=savings(plan, served, routes or 0, cost, van_cost),
        cost_per_km_paise=cost, cost_per_vehicle_day_paise=van_cost,
        version=plan.version, optimized_distance_m=plan.optimized_distance_m,
        manual_edits_distance_m=(
            plan.total_distance_m - plan.optimized_distance_m
            if plan.total_distance_m is not None and plan.optimized_distance_m is not None
            else None
        ),
        late_grace_minutes=grace, published_at=plan.published_at,
        published_by=UserRef(id=plan.published_by, name=publisher)
        if plan.published_by and publisher else None,
        demo_kind=plan.demo_kind,
        view_only=demo_access.view_only_in(bool(is_demo), plan, role),
    )  # fmt: skip


@router.post("/plans", response_model=PlanDetail, status_code=status.HTTP_201_CREATED)
async def create_plan(body: PlanCreate, claims: Console, session: TenantSession) -> PlanDetail:
    depot = await session.scalar(
        select(Depot).where(Depot.org_id == claims.org_id, Depot.id == body.depot_id)
    )
    if depot is None:
        raise field_error("depotId", "depot not found", code="validation_error", status_code=422)
    if body.vehicle_ids:
        found = set(
            await session.scalars(
                select(Vehicle.id).where(
                    Vehicle.org_id == claims.org_id, Vehicle.id.in_(body.vehicle_ids)
                )
            )
        )
        if found != set(body.vehicle_ids):
            raise field_error(
                "vehicleIds", "some vehicles were not found", code="validation_error",
                status_code=422,
            )  # fmt: skip
    plan = Plan(
        org_id=claims.org_id,
        depot_id=body.depot_id,
        plan_date=body.date,
        name=body.name,
        vehicle_ids=[str(v) for v in body.vehicle_ids] if body.vehicle_ids else None,
        default_service_s=body.default_service_s,
        demo_kind=await demo_access.kind_for_new_plan(session, claims.org_id, claims.role),
    )
    session.add(plan)
    await session.flush()
    await sync_orders(session, plan)
    await session.refresh(plan)
    return await _detail(session, plan, claims)


@router.get("/plans", response_model=list[PlanSummary])
async def list_plans(
    claims: Console,
    session: TenantSession,
    plan_date: Annotated[date | None, Query(alias="date")] = None,
) -> list[PlanSummary]:
    stmt = select(Plan).where(Plan.org_id == claims.org_id)
    if plan_date:
        stmt = stmt.where(Plan.plan_date == plan_date)
    plans = await session.scalars(stmt.order_by(Plan.plan_date.desc(), Plan.created_at.desc()))
    return [await _summary(session, p, claims.role) for p in plans]


PHOTO_LINK_TTL_S = 5 * 60


@router.get(
    "/stops/{stop_id}/photo",
    response_model=PodPhotoLink,
    summary="A short-lived link to a stop's delivery photo",
    responses={404: {"description": "not_found: no such stop, or no photo"}},
)
async def stop_photo(
    stop_id: uuid.UUID, claims: Console, session: TenantSession, request: Request
) -> PodPhotoLink:
    key = await session.scalar(
        select(Pod.photo_key).where(Pod.org_id == claims.org_id, Pod.route_stop_id == stop_id)
    )
    if key is None:
        raise AppError("this stop has no photo", code="not_found", status_code=404)
    now = request.app.state.clock()
    url = request.app.state.photo_store.presign_get(key, ttl_s=PHOTO_LINK_TTL_S)
    return PodPhotoLink(url=url, expires_at=now + timedelta(seconds=PHOTO_LINK_TTL_S))


@router.get(
    "/plans/{plan_id}/progress",
    response_model=PlanProgress,
    summary="Drivers' progress on a plan (small; poll it instead of the whole plan)",
    responses={304: {"description": "Not modified (If-None-Match matched the ETag)"}},
)
async def plan_progress(
    plan_id: uuid.UUID, claims: Console, session: TenantSession, request: Request
) -> Response:
    plan = await _plan(session, claims.org_id, plan_id)
    body = (await _progress(session, plan)).model_dump(mode="json", by_alias=True)
    digest = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
    etag = f'"{digest[:32]}"'
    headers = {"ETag": etag, "Cache-Control": "private, no-cache"}
    if if_none_match(request.headers.get("if-none-match"), etag):
        return Response(status_code=304, headers=headers)
    return JSONResponse(body, headers=headers)


async def _progress(s: AsyncSession, plan: Plan) -> PlanProgress:
    org = plan.org_id
    rows = await s.execute(
        select(
            RouteStop,
            Pod.synced_late,
            Pod.photo_key.is_not(None),
            Pod.code_status,
            Pod.photo_deleted_at.is_not(None),
            Pod.cod_collected_paise,
            Pod.note,
        )
        .join(Route, and_(Route.org_id == RouteStop.org_id, Route.id == RouteStop.route_id))
        .outerjoin(Pod, and_(Pod.org_id == RouteStop.org_id, Pod.route_stop_id == RouteStop.id))
        .where(RouteStop.org_id == org, Route.plan_id == plan.id)
        .order_by(RouteStop.route_id, RouteStop.sequence)
    )
    stops: dict[uuid.UUID, list[StopProgress]] = {}
    for st, synced_late, has_photo, code_status, photo_deleted, cod_collected, note in rows:
        stops.setdefault(st.route_id, []).append(
            StopProgress(
                id=st.id, status=st.status, arrived_at=st.arrived_at,
                completed_at=st.completed_at,
                failure_reason=st.failure_reason, synced_late=bool(synced_late),
                has_photo=bool(has_photo), code_status=code_status,
                photo_deleted=bool(photo_deleted), cod_collected_paise=cod_collected, note=note,
            )
        )  # fmt: skip
    routes = []
    for r in await s.scalars(
        select(Route).where(Route.org_id == org, Route.plan_id == plan.id).order_by(Route.id)
    ):
        mine = stops.get(r.id, [])
        routes.append(
            RouteProgress(
                id=r.id, status=r.status, started_at=r.started_at, completed_at=r.completed_at,
                done=sum(1 for x in mine if x.status in DONE_STOP_STATUSES),
                not_attempted=sum(1 for x in mine if x.status == "not_attempted"),
                stops=mine,
            )
        )  # fmt: skip
    return PlanProgress(
        plan_id=plan.id, version=plan.version, status=plan.status,
        started=plan.status == "published" and bool(await publish.started(s, plan)),
        routes=routes,
    )  # fmt: skip


@router.get("/plans/{plan_id}", response_model=PlanDetail)
async def get_plan(plan_id: uuid.UUID, claims: Console, session: TenantSession) -> PlanDetail:
    return await _detail(session, await _plan(session, claims.org_id, plan_id), claims)


def _lateness(late_s: int, grace_minutes: int) -> str | None:
    if late_s <= 0:
        return None
    return "grace" if late_s <= grace_minutes * 60 else "late"


async def _detail(s: AsyncSession, plan: Plan, claims: AccessClaims) -> PlanDetail:
    user_id = claims.user_id
    summary = await _summary(s, plan, claims.role)
    org = plan.org_id
    grace = summary.late_grace_minutes
    g = cast(Address.location, Geometry)
    stop_rows = await s.execute(
        select(
            RouteStop,
            Order,
            Address.raw_text,
            func.ST_Y(g),
            func.ST_X(g),
            Pod.synced_late,
            Pod.photo_key.is_not(None),
            Pod.code_status,
            Pod.photo_deleted_at.is_not(None),
            Pod.cod_collected_paise,
            Pod.note,
        )
        .join(Route, and_(Route.org_id == RouteStop.org_id, Route.id == RouteStop.route_id))
        .join(Order, and_(Order.org_id == RouteStop.org_id, Order.id == RouteStop.order_id))
        .join(Address, and_(Address.org_id == Order.org_id, Address.id == Order.address_id))
        # What the driver recorded (#71): at most one per stop.
        .outerjoin(Pod, and_(Pod.org_id == RouteStop.org_id, Pod.route_stop_id == RouteStop.id))
        .where(RouteStop.org_id == org, Route.plan_id == plan.id)
        .order_by(RouteStop.route_id, RouteStop.sequence)
    )
    stops: dict[uuid.UUID, list[RouteStopOut]] = {}
    loads: dict[uuid.UUID, int] = {}
    done: dict[uuid.UUID, int] = {}
    not_attempted: dict[uuid.UUID, int] = {}
    for row in stop_rows:
        st, o, text_, lat, lng, synced_late, has_photo, code_status = row[:8]
        photo_deleted, cod_collected, note = row[8:]
        late = (
            max(0, st.planned_arrival_s - o.time_window_end_s)
            if st.planned_arrival_s is not None and o.time_window_end_s is not None
            else 0
        )
        stops.setdefault(st.route_id, []).append(
            RouteStopOut(
                id=st.id, sequence=st.sequence, order_id=o.id, external_ref=o.external_ref,
                customer_name=o.customer_name, area=area_of(text_),
                location=LatLng(lat=lat, lng=lng) if lat is not None else None,
                planned_arrival_s=st.planned_arrival_s, planned_departure_s=st.planned_departure_s,
                time_window_start_s=o.time_window_start_s, time_window_end_s=o.time_window_end_s,
                demand=o.demand, late_s=late, lateness=_lateness(late, grace),
                status=st.status, arrived_at=st.arrived_at, completed_at=st.completed_at,
                failure_reason=st.failure_reason, synced_late=bool(synced_late),
                has_photo=bool(has_photo), code_status=code_status,
                photo_deleted=bool(photo_deleted), cod_amount_paise=o.cod_amount_paise,
                cod_collected_paise=cod_collected, note=note,
            )
        )  # fmt: skip
        loads[st.route_id] = loads.get(st.route_id, 0) + o.demand
        if st.status in DONE_STOP_STATUSES:
            done[st.route_id] = done.get(st.route_id, 0) + 1
        elif st.status == "not_attempted":
            not_attempted[st.route_id] = not_attempted.get(st.route_id, 0) + 1
    routes = []
    path_json = func.ST_AsGeoJSON(cast(Route.path, Geometry))
    for r, v, d, path in await s.execute(
        select(Route, Vehicle, Driver, path_json)
        .join(Vehicle, and_(Vehicle.org_id == Route.org_id, Vehicle.id == Route.vehicle_id))
        .outerjoin(Driver, and_(Driver.org_id == Route.org_id, Driver.id == Route.driver_id))
        .where(Route.org_id == org, Route.plan_id == plan.id)
        .order_by(Vehicle.registration_number, Route.id)
    ):
        routes.append(
            PlanRouteOut(
                id=r.id,
                vehicle=VehicleSummary(id=v.id, registration_number=v.registration_number,
                                       vehicle_type=v.vehicle_type),
                capacity=v.capacity,
                driver=DriverRef(id=d.id, name=d.name) if d else None,
                path=_encoded(path), path_source=r.path_source,
                planned_distance_m=r.planned_distance_m, planned_duration_s=r.planned_duration_s,
                planned_start_s=r.planned_start_s, planned_end_s=r.planned_end_s,
                load=loads.get(r.id, 0), stops=stops.get(r.id, []), shift_end_s=v.shift_end_s,
                over_capacity=max(0, loads.get(r.id, 0) - v.capacity),
                over_shift_s=max(0, (r.planned_end_s or 0) - v.shift_end_s), locked=r.locked,
                status=r.status, started_at=r.started_at, completed_at=r.completed_at,
                done=done.get(r.id, 0),
                not_attempted=not_attempted.get(r.id, 0),
            )
        )  # fmt: skip
    unserved = [
        UnservedOut(
            order_id=u.order_id,
            external_ref=o.external_ref,
            reason=u.reason,
            customer_name=o.customer_name,
            area=area_of(text_),
            location=LatLng(lat=lat, lng=lng) if lat is not None else None,
        )
        for u, o, text_, lat, lng in await s.execute(
            select(PlanUnserved, Order, Address.raw_text, func.ST_Y(g), func.ST_X(g))
            .join(
                Order, and_(Order.org_id == PlanUnserved.org_id, Order.id == PlanUnserved.order_id)
            )
            .join(Address, and_(Address.org_id == Order.org_id, Address.id == Order.address_id))
            .where(PlanUnserved.org_id == org, PlanUnserved.plan_id == plan.id)
            .order_by(Order.external_ref)
        )
    ]
    latest = await s.scalar(
        select(Job)
        .where(Job.org_id == org, Job.plan_id == plan.id)
        .order_by(Job.created_at.desc())
        .limit(1)
    )
    all_stops = [st for rt in routes for st in rt.stops]
    violations = PlanViolations(
        late_stops=sum(st.lateness == "late" for st in all_stops),
        grace_stops=sum(st.lateness == "grace" for st in all_stops),
        over_capacity_routes=sum(rt.over_capacity > 0 for rt in routes),
        over_shift_routes=sum(rt.over_shift_s > 0 for rt in routes),
    )
    last = (
        await s.execute(
            select(PlanEvent, User.name)
            .outerjoin(User, and_(User.org_id == PlanEvent.org_id, User.id == PlanEvent.user_id))
            .where(PlanEvent.org_id == org, PlanEvent.plan_id == plan.id)
            .order_by(PlanEvent.version.desc())
            .limit(1)
        )
    ).first()
    state = await edits.undo_state(s, plan, user_id)
    change = None
    if last:
        event, name = last
        who = UserRef(id=event.user_id, name=name) if event.user_id and name else None
        change = PlanChange(kind=event.kind, by=who, at=event.created_at)
    return PlanDetail(
        **summary.model_dump(),
        routes_detail=routes,
        unserved_orders=unserved,
        latest_job=job_out(latest) if latest else None,
        violations=violations,
        last_change=change,
        undo=PlanUndo(possible=state.possible, message=state.message),
        started=plan.status == "published" and bool(await publish.started(s, plan)),
    )


def _encoded(geojson: str | None) -> str | None:
    if not geojson:
        return None
    coords = json.loads(geojson)["coordinates"]
    return polyline.encode((lat, lng) for lng, lat in coords)


@router.delete("/plans/{plan_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_plan(plan_id: uuid.UUID, claims: Console, session: TenantSession) -> Response:
    plan = await _plan(session, claims.org_id, plan_id)
    await demo_access.require_changeable(session, plan, claims.role)
    if plan.status in ("published", "optimizing"):
        raise conflict(f"A {plan.status} plan can't be deleted")
    await session.execute(
        update(Order)
        .where(Order.org_id == claims.org_id, Order.plan_id == plan.id)
        .values(plan_id=None, status="pending")
    )
    await session.delete(plan)  # routes, stops, unserved and jobs go with it (CASCADE)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


async def _within_optimize_limit(request: Request, org_id: uuid.UUID) -> None:
    """At most `optimize_per_org_per_hour` runs per org in each hour (#120); 429 past it, with
    the wait in the message (the planner shows it as it is)."""
    settings = request.app.state.settings
    limit = settings.optimize_per_org_per_hour
    if not limit:
        return
    limiter = RateLimiter(get_resources(request).redis, settings.redis_key_prefix)
    hit = await limiter.hit(f"optimize:org:{org_id}", limit, 3600)
    if not hit.allowed:
        mins = max(1, math.ceil(hit.retry_after_s / 60))
        raise AppError(
            f"Optimize can run {limit} times an hour per company. Try again in {mins} min.",
            code="too_many_requests",
            status_code=429,
            headers={"Retry-After": str(hit.retry_after_s)},
        )


@router.post(
    "/plans/{plan_id}/optimize",
    response_model=JobOut,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Optimize a plan in the background",
)
async def optimize(
    request: Request, plan_id: uuid.UUID, claims: Console, body: OptimizeIn | None = None
) -> JobOut:
    settings = request.app.state.settings
    # Its own transaction, committed before the job is enqueued (the worker must find it).
    async with get_resources(request).sessions() as s:
        async with s.begin():
            # A job left "running" by a worker that died would block the plan forever;
            # queued jobs only count as stuck when no worker is alive to pick them up.
            alive = await workers_alive(
                get_resources(request).redis, settings.redis_key_prefix, settings.optimize_stale_s
            )
            await fail_stale_jobs(s, settings.optimize_stale_s, fail_queued=not alive)
            await set_org(s, claims.org_id)
            plan = await _plan(s, claims.org_id, plan_id)
            await demo_access.require_changeable(s, plan, claims.role)
            if body and body.version is not None and body.version != plan.version:
                await edits.lock_plan(s, claims.org_id, plan_id, body.version)  # raises
            if plan.status == "published":
                raise conflict("This plan is published and can't be optimized again")
            if not await plan_vehicles(s, plan):
                raise AppError(
                    "No active vehicles to plan with at this depot",
                    code="no_vehicles", status_code=422,
                )  # fmt: skip
            pending = await s.scalar(
                select(func.count()).where(
                    Order.org_id == claims.org_id,
                    Order.status.in_(("pending", "planned")),
                    (Order.plan_id == plan.id)
                    | (Order.plan_id.is_(None) & (Order.delivery_date == plan.plan_date)),
                )
            )
            if not pending:
                raise AppError(
                    "There are no orders to plan for this date", code="no_orders", status_code=422
                )
            await _within_optimize_limit(request, claims.org_id)
            job = Job(
                org_id=claims.org_id,
                kind="optimize_plan",
                plan_id=plan.id,
                created_by=claims.user_id,
                status="queued",
            )
            s.add(job)
            try:
                await s.flush()  # one active job per plan: the partial unique index decides
            except IntegrityError as exc:
                name = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
                if name == "uq_jobs_plan_id_active":
                    raise conflict("This plan is already being optimized") from None
                raise
            plan.status, plan.error = "optimizing", None
            job_id = job.id
        try:
            await request.app.state.jobs.enqueue(
                "optimize_plan",
                org_id=str(claims.org_id),
                job_id=str(job_id),
                time_limit_s=body.time_limit_s if body else None,
                keep_edits=bool(body and body.keep_edits),
            )
        except Exception:
            async with s.begin():
                await set_org(s, claims.org_id)
                job = await s.scalar(select(Job).where(Job.id == job_id))
                if job is not None:
                    job.status, job.error = "failed", "Couldn't start the optimization. Try again."
                plan = await _plan(s, claims.org_id, plan_id)
                plan.status = "failed"
            raise
        async with s.begin():
            await set_org(s, claims.org_id)
            job = await s.scalar(select(Job).where(Job.org_id == claims.org_id, Job.id == job_id))
            log.info("optimize queued", plan_id=str(plan_id), job_id=str(job_id))
            return job_out(job)


@router.get("/jobs/{job_id}", response_model=JobOut, tags=["jobs"])
async def get_job(job_id: uuid.UUID, claims: Console, session: TenantSession) -> JobOut:
    job = await session.scalar(select(Job).where(Job.org_id == claims.org_id, Job.id == job_id))
    if job is None:
        raise not_found("job")
    return job_out(job)


# --------------------------------------------------------------------------- edits (#14)


def _osrm(request: Request) -> tuple[str | None, Any]:
    """OSRM URL and fetch function (tests swap in a fake via app.state.osrm_fetch)."""
    return request.app.state.settings.osrm_url, getattr(request.app.state, "osrm_fetch", None)


@router.post("/plans/{plan_id}/edits", response_model=PlanDetail, summary="Move one order")
async def edit_plan(
    request: Request, plan_id: uuid.UUID, body: PlanEditIn, claims: Console,
    session: TenantSession,
) -> PlanDetail:  # fmt: skip
    """Reorder a stop, move it to another route, put an unserved order on a route, or take a
    stop off its route (`toRouteId: null`). Changed routes get new times, km and road lines.
    Breaking a time window, the capacity or the shift is allowed and reported."""
    plan = await edits.lock_plan(session, claims.org_id, plan_id, body.version)
    await demo_access.require_changeable(session, plan, claims.role)
    url, fetch = _osrm(request)
    await edits.edit(session, plan, claims.user_id, body.order_id, body.to_route_id,
                     body.to_index, url, fetch)  # fmt: skip
    return await _detail(session, plan, claims)


@router.post("/plans/{plan_id}/undo", response_model=PlanDetail, summary="Undo your latest edit")
async def undo_edit(
    request: Request, plan_id: uuid.UUID, body: PlanVersionIn, claims: Console,
    session: TenantSession,
) -> PlanDetail:  # fmt: skip
    plan = await edits.lock_plan(session, claims.org_id, plan_id, body.version)
    await demo_access.require_changeable(session, plan, claims.role)
    url, fetch = _osrm(request)
    await edits.undo(session, plan, claims.user_id, request.app.state.clock(), url, fetch)
    return await _detail(session, plan, claims)


@router.get("/plans/{plan_id}/events", response_model=list[PlanEventOut])
async def plan_events(
    plan_id: uuid.UUID, claims: Console, session: TenantSession
) -> list[PlanEventOut]:
    plan = await _plan(session, claims.org_id, plan_id)
    rows = await session.execute(
        select(PlanEvent, User.name)
        .outerjoin(User, and_(User.org_id == PlanEvent.org_id, User.id == PlanEvent.user_id))
        .where(PlanEvent.org_id == claims.org_id, PlanEvent.plan_id == plan.id)
        .order_by(PlanEvent.version.desc())
    )
    return [
        PlanEventOut(
            id=e.id, kind=e.kind, version=e.version,
            by=UserRef(id=e.user_id, name=name) if e.user_id and name else None,
            at=e.created_at, undone=e.undone_at is not None, detail=e.detail,
        )
        for e, name in rows
    ]  # fmt: skip


# --------------------------------------------------------------------------- publish (#14)


@router.post("/plans/{plan_id}/publish", response_model=PlanDetail, summary="Publish to drivers")
async def publish_plan(
    request: Request, plan_id: uuid.UUID, body: PublishIn, claims: Console,
    session: TenantSession,
) -> PlanDetail:  # fmt: skip
    """409 `cannot_publish` (details: past date, a route without a driver, a driver on two
    routes or inactive) or `has_violations` (details: late, over capacity, past the shift;
    send `acceptViolations: true` to publish anyway)."""
    plan = await edits.lock_plan(session, claims.org_id, plan_id, body.version)
    await demo_access.require_changeable(session, plan, claims.role)
    await publish.publish(session, plan, claims.user_id, request.app.state.clock(),
                          accept_violations=body.accept_violations)  # fmt: skip
    return await _detail(session, plan, claims)


@router.post("/plans/{plan_id}/unpublish", response_model=PlanDetail, summary="Unpublish")
async def unpublish_plan(
    plan_id: uuid.UUID, body: PlanVersionIn, claims: Console, session: TenantSession
) -> PlanDetail:
    """Only before any route starts (409 `route_started` otherwise)."""
    plan = await edits.lock_plan(session, claims.org_id, plan_id, body.version)
    await demo_access.require_changeable(session, plan, claims.role)
    await publish.unpublish(session, plan, claims.user_id)
    return await _detail(session, plan, claims)


@router.put("/plans/{plan_id}/routes/{route_id}/driver", response_model=PlanDetail,
            summary="Pick a route's driver")  # fmt: skip
async def set_route_driver(
    plan_id: uuid.UUID, route_id: uuid.UUID, body: RouteDriverIn, claims: Console,
    session: TenantSession,
) -> PlanDetail:  # fmt: skip
    """Before publishing: any active driver who isn't on another route, or none. After: until
    the route starts, and the route moves to the new driver's app."""
    plan = await edits.lock_plan(session, claims.org_id, plan_id, body.version)
    await demo_access.require_changeable(session, plan, claims.role)
    await publish.set_driver(session, plan, route_id, body.driver_id, claims.user_id)
    return await _detail(session, plan, claims)
