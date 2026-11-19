"""Plans and optimization (#12). Console roles; drivers get 403.

    POST   /v1/plans                    create a draft plan for a date and depot
    GET    /v1/plans?date=              list
    GET    /v1/plans/{id}               routes with stops, unserved orders, warnings, last job
    DELETE /v1/plans/{id}               delete a draft (its orders become unplanned again)
    POST   /v1/plans/{id}/optimize      202 + job; 409 if a run is active or it's published
    GET    /v1/jobs/{id}                status, stage, progress, result or error

Optimizing re-syncs the plan with the date's unplanned orders first (orders imported after the
plan was created), unless it's published. One active job per plan is enforced by the database
(uq_jobs_plan_id_active); stale jobs ("worker stopped") are failed before that check.
"""

from __future__ import annotations

import json
import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response, status
from geoalchemy2 import Geometry
from sqlalchemy import and_, cast, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import TenantSession, require_role
from app.auth.tokens import AccessClaims
from app.db.models import (
    Address,
    Depot,
    Driver,
    Job,
    Order,
    Org,
    Plan,
    PlanUnserved,
    Route,
    RouteStop,
    Vehicle,
)
from app.deps import get_resources, set_org
from app.errors import AppError, field_error
from app.log import get_logger
from app.orders.address import area_of
from app.plans import polyline
from app.plans.runner import fail_stale_jobs, plan_vehicles, sync_orders, workers_alive
from app.schemas import (
    DepotRef,
    DriverRef,
    JobOut,
    LatLng,
    OptimizeIn,
    PlanCreate,
    PlanDetail,
    PlanRouteOut,
    PlanSavings,
    PlanSummary,
    PlanWarning,
    RouteStopOut,
    UnservedOut,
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


async def _summary(s: AsyncSession, plan: Plan) -> PlanSummary:
    depot = await s.scalar(
        select(Depot).where(Depot.org_id == plan.org_id, Depot.id == plan.depot_id)
    )
    dg = cast(Depot.location, Geometry)
    depot_point = (
        await s.execute(select(func.ST_Y(dg), func.ST_X(dg)).where(Depot.id == plan.depot_id))
    ).first()
    cost, van_cost = (
        await s.execute(
            select(Org.cost_per_km_paise, Org.cost_per_vehicle_day_paise).where(
                Org.id == plan.org_id
            )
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
    )
    session.add(plan)
    await session.flush()
    await sync_orders(session, plan)
    await session.refresh(plan)
    return await _detail(session, plan)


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
    return [await _summary(session, p) for p in plans]


@router.get("/plans/{plan_id}", response_model=PlanDetail)
async def get_plan(plan_id: uuid.UUID, claims: Console, session: TenantSession) -> PlanDetail:
    return await _detail(session, await _plan(session, claims.org_id, plan_id))


async def _detail(s: AsyncSession, plan: Plan) -> PlanDetail:
    summary = await _summary(s, plan)
    org = plan.org_id
    g = cast(Address.location, Geometry)
    stop_rows = await s.execute(
        select(RouteStop, Order, Address.raw_text, func.ST_Y(g), func.ST_X(g))
        .join(Route, and_(Route.org_id == RouteStop.org_id, Route.id == RouteStop.route_id))
        .join(Order, and_(Order.org_id == RouteStop.org_id, Order.id == RouteStop.order_id))
        .join(Address, and_(Address.org_id == Order.org_id, Address.id == Order.address_id))
        .where(RouteStop.org_id == org, Route.plan_id == plan.id)
        .order_by(RouteStop.route_id, RouteStop.sequence)
    )
    stops: dict[uuid.UUID, list[RouteStopOut]] = {}
    loads: dict[uuid.UUID, int] = {}
    for st, o, text_, lat, lng in stop_rows:
        stops.setdefault(st.route_id, []).append(
            RouteStopOut(
                id=st.id, sequence=st.sequence, order_id=o.id, external_ref=o.external_ref,
                customer_name=o.customer_name, area=area_of(text_),
                location=LatLng(lat=lat, lng=lng) if lat is not None else None,
                planned_arrival_s=st.planned_arrival_s, planned_departure_s=st.planned_departure_s,
                time_window_start_s=o.time_window_start_s, time_window_end_s=o.time_window_end_s,
                demand=o.demand,
            )
        )  # fmt: skip
        loads[st.route_id] = loads.get(st.route_id, 0) + o.demand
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
                load=loads.get(r.id, 0), stops=stops.get(r.id, []),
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
    return PlanDetail(
        **summary.model_dump(),
        routes_detail=routes,
        unserved_orders=unserved,
        latest_job=job_out(latest) if latest else None,
    )


def _encoded(geojson: str | None) -> str | None:
    if not geojson:
        return None
    coords = json.loads(geojson)["coordinates"]
    return polyline.encode((lat, lng) for lng, lat in coords)


@router.delete("/plans/{plan_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_plan(plan_id: uuid.UUID, claims: Console, session: TenantSession) -> Response:
    plan = await _plan(session, claims.org_id, plan_id)
    if plan.status in ("published", "optimizing"):
        raise conflict(f"A {plan.status} plan can't be deleted")
    await session.execute(
        update(Order)
        .where(Order.org_id == claims.org_id, Order.plan_id == plan.id)
        .values(plan_id=None, status="pending")
    )
    await session.delete(plan)  # routes, stops, unserved and jobs go with it (CASCADE)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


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
