"""The optimize job (#12): load the plan, build the matrix, solve, check, save.

    load (org-scoped transaction) -> matrix (OSRM, straight-line fallback) -> solve (in a
    separate process when the worker has a pool) -> check_solution -> save (one transaction)

No database connection is held while the matrix is built or the solver runs. A heartbeat task
updates the job (heartbeat_at, stage, progress) every few seconds; a job without a heartbeat
for `optimize_stale_s` is failed by `fail_stale_jobs` ("worker stopped").
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Callable
from concurrent.futures import Executor
from datetime import datetime
from typing import Any, Self

from geoalchemy2 import Geometry
from redis.asyncio import Redis
from routewise_optimizer.baseline import nearest_neighbour
from routewise_optimizer.checks import check_solution
from routewise_optimizer.matrix_builder import LatLng as MLatLng
from routewise_optimizer.matrix_builder import Matrix, RoutePath, build_matrix, build_route_path
from routewise_optimizer.vrptw import (
    VrpProblem,
    VrpSolution,
    best_of,
    solution_limit_for,
    solve,
    start_variants,
)
from sqlalchemy import and_, cast, delete, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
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
from app.deps import set_org
from app.log import get_logger
from app.plans import build, edits

log = get_logger(__name__)
Sessions = async_sessionmaker[AsyncSession]
DAY_S = 86_400


class PlanError(RuntimeError):
    """A problem the dispatcher can act on (no vehicles, no orders...)."""


WORKER_HEARTBEAT_KEY = "workers:heartbeat"


async def write_worker_heartbeat(redis: Redis, prefix: str, ttl_s: int) -> None:
    """Any running worker writes this every few seconds: "a worker is alive" (wall clock)."""
    await redis.set(f"{prefix}{WORKER_HEARTBEAT_KEY}", f"{time.time():.3f}", ex=ttl_s)


async def workers_alive(redis: Redis, prefix: str, stale_s: int) -> bool:
    """True if some worker heartbeated within `stale_s` seconds."""
    raw = await redis.get(f"{prefix}{WORKER_HEARTBEAT_KEY}")
    if raw is None:
        return False
    try:
        return time.time() - float(raw) <= stale_s
    except ValueError:
        return False


async def fail_stale_jobs(session: AsyncSession, stale_s: int, *, fail_queued: bool) -> int:
    """Fail stale jobs in every org (SECURITY DEFINER, see ADR 0001): running jobs with no job
    heartbeat for `stale_s`, and, only if `fail_queued` (no worker alive), queued jobs older
    than `stale_s`. Returns how many were failed."""
    return int(
        await session.scalar(
            text("SELECT fail_stale_jobs(:s, :q)"), {"s": stale_s, "q": fail_queued}
        )
        or 0
    )


async def sync_orders(s: AsyncSession, plan: Plan) -> int:
    """Attach the date's unplanned orders to the plan (orders added after it was created)."""
    result = await s.execute(
        update(Order)
        .where(
            Order.org_id == plan.org_id,
            Order.delivery_date == plan.plan_date,
            Order.plan_id.is_(None),
            Order.status == "pending",
        )
        .values(plan_id=plan.id)
    )
    return result.rowcount or 0


async def plan_vehicles(s: AsyncSession, plan: Plan) -> list[Vehicle]:
    stmt = select(Vehicle).where(Vehicle.org_id == plan.org_id, Vehicle.is_active)
    if plan.vehicle_ids:
        stmt = stmt.where(Vehicle.id.in_([uuid.UUID(v) for v in plan.vehicle_ids]))
    else:
        stmt = stmt.where(Vehicle.depot_id == plan.depot_id)
    return list(await s.scalars(stmt.order_by(Vehicle.registration_number, Vehicle.id)))


async def _point(s: AsyncSession, model: Any, id_: uuid.UUID) -> tuple[float, float] | None:
    g = cast(model.location, Geometry)
    row = (await s.execute(select(func.ST_Y(g), func.ST_X(g)).where(model.id == id_))).first()
    return (row[0], row[1]) if row and row[0] is not None else None


async def plan_orders(s: AsyncSession, plan: Plan) -> list[build.OrderIn]:
    g = cast(Address.location, Geometry)
    rows = await s.execute(
        select(Order, Address.geocode_status, func.ST_Y(g), func.ST_X(g))
        .join(Address, and_(Address.org_id == Order.org_id, Address.id == Order.address_id))
        .where(
            Order.org_id == plan.org_id,
            Order.plan_id == plan.id,
            Order.status.in_(("pending", "planned")),
        )
        .order_by(Order.external_ref)
    )
    out = []
    for o, pin, lat, lng in rows:
        window = (
            (o.time_window_start_s, o.time_window_end_s)
            if o.time_window_start_s is not None and o.time_window_end_s is not None
            else None
        )
        out.append(
            build.OrderIn(
                id=o.id,
                demand=o.demand,
                service_s=build.service_s(o.service_time_s, plan.default_service_s),
                window=window,
                location=(lat, lng) if lat is not None and pin != "failed" else None,
                pin_status=pin,
            )
        )
    return out


class _Heartbeat:
    """Updates the job every `every_s` seconds while the slow steps run."""

    def __init__(self, sessions: Sessions, org_id: uuid.UUID, job_id: uuid.UUID,
                 now: Callable[[], datetime], every_s: float) -> None:  # fmt: skip
        self.sessions, self.org_id, self.job_id = sessions, org_id, job_id
        self.now, self.every_s = now, every_s
        self.stage, self.progress = "loading", 0.0
        self._task: asyncio.Task | None = None

    async def beat(self) -> None:
        async with self.sessions() as s, s.begin():
            await set_org(s, self.org_id)
            await s.execute(
                update(Job)
                .where(Job.org_id == self.org_id, Job.id == self.job_id)
                .values(heartbeat_at=self.now(), stage=self.stage, progress=self.progress)
            )

    async def set(self, stage: str, progress: float) -> None:
        self.stage, self.progress = stage, progress
        await self.beat()

    async def _loop(self) -> None:
        while True:
            await asyncio.sleep(self.every_s)
            try:
                await self.beat()
            except Exception as exc:  # noqa: BLE001 - a missed beat must not kill the job
                log.warning("heartbeat failed", error=type(exc).__name__)

    def __enter__(self) -> Self:
        self._task = asyncio.get_running_loop().create_task(self._loop())
        return self

    def __exit__(self, *exc: object) -> None:
        if self._task:
            self._task.cancel()


async def run_optimize(
    sessions: Sessions,
    settings: Settings,
    org_id: uuid.UUID,
    job_id: uuid.UUID,
    *,
    now: Callable[[], datetime],
    pool: Executor | None = None,
    osrm_fetch: Callable[..., Any] | None = None,
    time_limit: float | None = None,
    keep_edits: bool = False,
) -> None:
    hb = _Heartbeat(sessions, org_id, job_id, now, settings.optimize_heartbeat_s)
    try:
        with hb:
            await _run(sessions, settings, org_id, job_id, hb, now, pool, osrm_fetch, time_limit,
                       keep_edits)  # fmt: skip
    except Exception as exc:
        message = str(exc) if isinstance(exc, PlanError) else (
            "The optimization failed unexpectedly. Previous routes were kept; try again."
        )  # fmt: skip
        log.exception("optimize failed", job_id=str(job_id), error=type(exc).__name__)
        async with sessions() as s, s.begin():
            await set_org(s, org_id)
            job = await s.scalar(select(Job).where(Job.org_id == org_id, Job.id == job_id))
            if job is None:
                return
            job.status, job.error, job.finished_at = "failed", message, now()
            plan = await s.scalar(select(Plan).where(Plan.org_id == org_id, Plan.id == job.plan_id))
            if plan is not None:
                has_routes = await s.scalar(
                    select(func.count()).select_from(Route).where(Route.plan_id == plan.id)
                )
                plan.status = "ready" if has_routes else "failed"
                plan.error = message


async def _run(
    sessions: Sessions, settings: Settings, org_id: uuid.UUID, job_id: uuid.UUID,
    hb: _Heartbeat, now: Callable[[], datetime], pool: Executor | None,
    osrm_fetch: Callable[..., Any] | None, time_limit: float | None, keep_edits: bool = False,
) -> None:  # fmt: skip
    # 1. Load (and pick up orders added since the plan was created).
    async with sessions() as s, s.begin():
        await set_org(s, org_id)
        job = await s.scalar(select(Job).where(Job.org_id == org_id, Job.id == job_id))
        if job is None or job.status != "queued":
            return  # failed as stale, or already handled
        job.status, job.started_at, job.heartbeat_at = "running", now(), now()
        job.stage, job.progress = "loading", 0.05
        plan = await s.scalar(select(Plan).where(Plan.org_id == org_id, Plan.id == job.plan_id))
        if plan is None:
            raise PlanError("The plan no longer exists.")
        if plan.status == "published":
            raise PlanError("This plan is published and can't be optimized again.")
        added = await sync_orders(s, plan)
        vehicles = [
            build.VehicleIn(v.id, v.capacity, (v.shift_start_s, v.shift_end_s))
            for v in await plan_vehicles(s, plan)
        ]
        orders = await plan_orders(s, plan)
        depot = await _point(s, Depot, plan.depot_id)
        costs = (
            await s.execute(
                select(Org.cost_per_vehicle_day_paise, Org.cost_per_km_paise).where(
                    Org.id == org_id
                )
            )
        ).one()
        van_cost = build.van_cost_m(*costs)
        plan_id, default_limit = plan.id, time_limit
        # "Keep my changes" (#14): edited routes stay as they are, with their vans and orders,
        # and orders a dispatcher took off a route stay unserved. The rest is optimized.
        kept_vans: set[uuid.UUID] = set()
        kept_orders: set[uuid.UUID] = set()
        removed: set[uuid.UUID] = set()
        kept_m = kept_s = 0
        if keep_edits:
            for r in await s.scalars(
                select(Route).where(Route.org_id == org_id, Route.plan_id == plan.id, Route.locked)
            ):
                kept_vans.add(r.vehicle_id)
                kept_m += r.planned_distance_m
                kept_s += r.planned_duration_s
            kept_orders = set(
                await s.scalars(
                    select(RouteStop.order_id)
                    .join(
                        Route,
                        and_(Route.org_id == RouteStop.org_id, Route.id == RouteStop.route_id),
                    )
                    .where(RouteStop.org_id == org_id, Route.plan_id == plan.id, Route.locked)
                )
            )
            removed = set(
                await s.scalars(
                    select(PlanUnserved.order_id).where(
                        PlanUnserved.org_id == org_id,
                        PlanUnserved.plan_id == plan.id,
                        PlanUnserved.reason == "removed",
                    )
                )
            )
    if not vehicles:
        raise PlanError("No active vehicles to plan with at this depot.")
    if not orders:
        raise PlanError("There are no orders to plan for this date.")
    if depot is None:
        raise PlanError("The depot has no location.")

    servable, unserved = build.classify(orders, vehicles)
    fixed = kept_orders | removed  # not for the solver to place
    unserved = {k: v for k, v in unserved.items() if k not in fixed}
    # The solver gets the rest; the baseline (km saved) always plans everything, so savings
    # stay comparable whether edits were kept or not.
    solve_idx = [i for i, o in enumerate(servable) if o.id not in fixed]
    solve_orders = [servable[i] for i in solve_idx]
    solve_vans = [v for v in vehicles if v.id not in kept_vans]

    # 2. Matrix (OSRM, else straight-line).
    await hb.set("matrix", 0.1)
    points = [MLatLng(*depot)] + [MLatLng(*o.location) for o in servable]  # type: ignore[misc]
    matrix: Matrix = await asyncio.to_thread(
        build_matrix, points, settings.osrm_url, fetch=osrm_fetch, timeout_s=30.0
    )

    # 3. Solve, out of process when we have a pool (OR-Tools is CPU-bound).
    limit = build.time_limit_s(len(servable), default_limit, settings.optimize_max_time_s)
    routes: list[build.RouteOut] = []
    paths: list[RoutePath] = []
    baseline_m: int | None = None
    baseline_served: int | None = None
    baseline_vehicles: int | None = None
    solver_start: str | None = None
    hit_time_limit = False
    total_m = total_s = 0
    if solve_orders and not solve_vans:
        unserved.update({o.id: "no_room" for o in solve_orders})
    if solve_orders and solve_vans:
        await hb.set("solving", 0.3)
        sub = [0, *(i + 1 for i in solve_idx)]
        problem = build.build_problem(
            solve_orders,
            solve_vans,
            [[matrix.distance_m[a][b] for b in sub] for a in sub],
            [[matrix.duration_s[a][b] for b in sub] for a in sub],
            time_limit=limit,
            van_cost_m=van_cost,
            long_leg_threshold_m=settings.optimize_long_leg_threshold_m,
            long_leg_penalty_pct=settings.optimize_long_leg_penalty_pct,
            # More solutions for large plans (#30): 500 stops need ~700 to reach 15%+.
            solution_limit=solution_limit_for(len(solve_orders), settings.optimize_solution_limit),
        )
        t0 = time.monotonic()
        solution = await _solve(problem, pool, settings.optimize_starts)
        log.info("solved", job_id=str(job_id), stops=len(servable), seconds=round(time.monotonic() - t0, 1),
                 status=solution.status, start=solution.first_solution,
                 hit_time_limit=solution.hit_time_limit)  # fmt: skip
        solver_start, hit_time_limit = solution.first_solution, solution.hit_time_limit
        if solution.status != "ok":
            raise PlanError("The solver found no solution in time. Try again with more time.")
        # 4. Check every route independently before saving anything.
        await hb.set("checking", 0.9)
        problems = check_solution(problem, solution)
        if problems:
            log.error("solution failed checks", job_id=str(job_id), problems=problems[:5])
            raise RuntimeError("solution failed checks")
        routes, dropped = build.interpret(solution, solve_orders, solve_vans)
        unserved.update(dropped)
        total_m = sum(r.distance_m for r in routes)
        total_s = sum(r.duration_s for r in routes)

    if servable and fixed:
        full = build.build_problem(
            servable, vehicles, matrix.distance_m, matrix.duration_s, time_limit=limit,
            van_cost_m=van_cost,
        )  # fmt: skip
    elif solve_orders and solve_vans:
        full = problem
    else:
        full = None
    if full is not None:
        # "Manual-style planning" on the whole problem, for km saved (checked like any plan).
        base = await _run_in(pool, nearest_neighbour, full)
        if check_solution(full, base):
            log.warning("baseline failed checks; km saved not reported", job_id=str(job_id))
        else:
            baseline_m = base.total_distance_m
            baseline_served = len(servable) - len(base.dropped)
            baseline_vehicles = base.vehicles_used

    if routes:
        # Road paths to draw (depot -> stops -> depot), fetched per route in parallel.
        await hb.set("paths", 0.93)
        location = {o.id: o.location for o in servable}
        paths = list(
            await asyncio.gather(
                *(
                    asyncio.to_thread(
                        build_route_path,
                        [depot, *(location[s.order_id] for s in r.stops), depot],
                        settings.osrm_url,
                        fetch=osrm_fetch,
                        timeout_s=30.0,
                    )
                    for r in routes
                )
            )
        )

    warnings = build.warnings_for(
        matrix_source=matrix.source,
        servable=servable,
        snap_m=matrix.snap_distance_m,
        unserved=unserved,
        straight_paths=sum(p.source != "osrm" for p in paths),
    )

    # 5. Save, in one transaction: replace the plan's draft routes.
    await hb.set("saving", 0.95)
    async with sessions() as s, s.begin():
        await set_org(s, org_id)
        plan = await s.scalar(
            select(Plan).where(Plan.org_id == org_id, Plan.id == plan_id).with_for_update()
        )
        if plan is None or plan.status == "published":
            raise PlanError("The plan changed while it was being optimized.")
        mine = (Route.org_id == org_id) & (Route.plan_id == plan_id)
        await s.execute(delete(Route).where(mine, ~Route.locked if keep_edits else True))
        await s.execute(
            delete(PlanUnserved).where(
                PlanUnserved.org_id == org_id,
                PlanUnserved.plan_id == plan_id,
                PlanUnserved.reason != "removed" if keep_edits else True,
            )
        )
        # Drivers already on kept routes aren't given a second one.
        busy = set(await s.scalars(select(Route.driver_id).where(mine))) if keep_edits else set()
        drivers = {
            d.default_vehicle_id: d.id
            for d in await s.scalars(
                select(Driver).where(
                    Driver.org_id == org_id,
                    Driver.is_active,
                    Driver.default_vehicle_id.in_([r.vehicle_id for r in routes]),
                )
            )
            if d.id not in busy
        } if routes else {}  # fmt: skip
        routed: list[uuid.UUID] = list(kept_orders)
        for r, path in zip(routes, paths, strict=True):
            route = Route(
                org_id=org_id, plan_id=plan_id, vehicle_id=r.vehicle_id,
                driver_id=drivers.get(r.vehicle_id), planned_distance_m=r.distance_m,
                planned_duration_s=r.duration_s, planned_start_s=r.start_s, planned_end_s=r.end_s,
                path=_linestring(path.points), path_source=path.source,
            )  # fmt: skip
            s.add(route)
            await s.flush()
            for st in r.stops:
                s.add(
                    RouteStop(
                        org_id=org_id, route_id=route.id, order_id=st.order_id,
                        sequence=st.sequence, planned_arrival_s=st.arrival_s,
                        planned_departure_s=st.departure_s,
                    )
                )  # fmt: skip
                routed.append(st.order_id)
        for order_id, reason in unserved.items():
            s.add(PlanUnserved(org_id=org_id, plan_id=plan_id, order_id=order_id, reason=reason))
        in_plan = [o.id for o in orders]
        await s.execute(
            update(Order)
            .where(Order.org_id == org_id, Order.id.in_(in_plan))
            .values(status="pending")
        )
        if routed:
            await s.execute(
                update(Order)
                .where(Order.org_id == org_id, Order.id.in_(routed))
                .values(status="planned")
            )
        plan.status, plan.error = "ready", None
        total_m, total_s = total_m + kept_m, total_s + kept_s  # kept routes count too
        plan.total_distance_m, plan.total_duration_s = total_m, total_s
        plan.matrix_source, plan.warnings, plan.optimized_at = matrix.source, warnings, now()
        plan.baseline_distance_m, plan.baseline_served = baseline_m, baseline_served
        plan.baseline_vehicles = baseline_vehicles
        plan.optimized_distance_m = total_m
        job = await s.scalar(select(Job).where(Job.org_id == org_id, Job.id == job_id))
        assert job is not None
        # A new version: tabs that still show the old routes get "plan changed" on their next
        # edit, and earlier edits can't be undone any more.
        await edits.record(s, plan, job.created_by, "optimize",
                           {"jobId": str(job_id), "keepEdits": keep_edits})  # fmt: skip
        job.status, job.stage, job.progress, job.finished_at = "done", "done", 1.0, now()
        job.heartbeat_at = now()
        job.result = {
            "ordersAdded": added,
            "orders": len(orders),
            "routes": len(routes) + len(kept_vans),
            "keptRoutes": len(kept_vans),
            "planned": len(routed),
            "unserved": len(unserved),
            "totalDistanceM": total_m,
            "totalDurationS": total_s,
            "matrixSource": matrix.source,
            "baselineDistanceM": baseline_m,
            "timeLimitS": limit,
            # Which start won, and whether the time cap (not the solution limit) ended the
            # search: then re-running may give a different plan.
            "solverStart": solver_start,
            "hitTimeLimit": hit_time_limit,
        }
    log.info("optimize done", job_id=str(job_id), routes=len(routes), unserved=len(unserved))


async def _solve(problem: VrpProblem, pool: Executor | None, starts: int) -> VrpSolution:
    """Every start at once (the worker's pool has one process per start); the cheapest wins."""
    variants = start_variants(problem, starts)
    return best_of(await asyncio.gather(*(_run_in(pool, solve, v) for v in variants)))


async def _run_in(pool: Executor | None, fn: Callable[..., Any], *args: Any) -> Any:
    """CPU-bound work: in the worker's process pool, else a thread (tests)."""
    if pool is None:
        return await asyncio.to_thread(fn, *args)
    return await asyncio.get_running_loop().run_in_executor(pool, fn, *args)


def _linestring(points: list[MLatLng]) -> str:
    pts = points if len(points) >= 2 else [*points, *points]  # a line needs two points
    return "SRID=4326;LINESTRING(" + ", ".join(f"{p.lng} {p.lat}" for p in pts) + ")"
