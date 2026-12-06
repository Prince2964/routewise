"""Plan -> solver problem -> routes (#12). Pure: no I/O, so it's easy to test.

Node 0 is the depot; node i (i >= 1) is the i-th servable order. Every vehicle starts and ends
at the depot. Units follow the optimizer: whole meters, whole seconds, clock times in seconds
since midnight.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from routewise_optimizer.vrptw import SolveOptions, Stop, VrpProblem, VrpSolution
from routewise_optimizer.vrptw import Vehicle as SolverVehicle

DAY_S = 86_400
SNAP_WARN_M = 500


@dataclass(frozen=True)
class OrderIn:
    id: uuid.UUID
    demand: int
    service_s: int
    window: tuple[int, int] | None
    location: tuple[float, float] | None  # (lat, lng)
    pin_status: str  # addresses.geocode_status


@dataclass(frozen=True)
class VehicleIn:
    id: uuid.UUID
    capacity: int
    shift: tuple[int, int]


@dataclass
class StopOut:
    order_id: uuid.UUID
    sequence: int
    arrival_s: int
    departure_s: int


@dataclass
class RouteOut:
    vehicle_id: uuid.UUID
    start_s: int
    end_s: int
    distance_m: int
    duration_s: int
    stops: list[StopOut] = field(default_factory=list)


def time_limit_s(stops: int, override: float | None, cap: float) -> float:
    """10 s up to 100 stops, 30 s above (#30: 500 stops reach 15%+ fewer km than nearest
    neighbour well within it); an override within the cap."""
    if override is not None:
        return max(1.0, min(override, cap))
    return 10.0 if stops <= 100 else min(30.0, cap)


def service_s(order_service_s: int, default_s: int) -> int:
    return order_service_s if order_service_s > 0 else default_s


def classify(
    orders: list[OrderIn], vehicles: list[VehicleIn]
) -> tuple[list[OrderIn], dict[uuid.UUID, str]]:
    """Split orders into those the solver can try and those it can't, with the reason."""
    max_cap = max((v.capacity for v in vehicles), default=0)
    earliest = min((v.shift[0] for v in vehicles), default=0)
    latest = max((v.shift[1] for v in vehicles), default=0)
    servable: list[OrderIn] = []
    unserved: dict[uuid.UUID, str] = {}
    for o in orders:
        if o.location is None:
            unserved[o.id] = "no_location"
        elif o.demand > max_cap:
            unserved[o.id] = "too_large"
        elif o.window is not None and (o.window[1] < earliest or o.window[0] > latest):
            unserved[o.id] = "outside_shifts"
        else:
            servable.append(o)
    return servable, unserved


def build_problem(
    servable: list[OrderIn],
    vehicles: list[VehicleIn],
    distance_m: list[list[int]],
    duration_s: list[list[int]],
    *,
    time_limit: float,
    van_cost_m: int = 0,
    long_leg_threshold_m: int = 0,
    long_leg_penalty_pct: int = 0,
    solution_limit: int = 0,
) -> VrpProblem:
    """`van_cost_m`: each used van's fixed cost, in meters' worth (see `van_cost_m()`)."""
    stops = [
        Stop(
            node=i + 1,
            demand=o.demand,
            service_s=o.service_s,
            time_window=o.window,
            id=str(o.id),
        )
        for i, o in enumerate(servable)
    ]
    solver_vehicles = [
        SolverVehicle(
            capacity=v.capacity,
            start_node=0,
            end_node=0,
            shift=v.shift,
            fixed_cost=van_cost_m,
            id=str(v.id),
        )
        for v in vehicles
    ]
    return VrpProblem(
        distance_m=distance_m,
        duration_s=duration_s,
        stops=stops,
        vehicles=solver_vehicles,
        options=SolveOptions(
            time_limit_s=time_limit,
            long_leg_threshold_m=long_leg_threshold_m,
            long_leg_penalty_pct=long_leg_penalty_pct,
            solution_limit=solution_limit,
        ),
    )


def van_cost_m(cost_per_vehicle_day_paise: int, cost_per_km_paise: int) -> int:
    """A van-day in meters' worth of driving, the solver's cost unit: ₹1,800 at ₹8/km is
    225 km = 225,000 m. 0 when km are free (the van cost can't be weighed against them)."""
    if cost_per_km_paise <= 0:
        return 0
    return cost_per_vehicle_day_paise * 1000 // cost_per_km_paise


def interpret(
    solution: VrpSolution, servable: list[OrderIn], vehicles: list[VehicleIn]
) -> tuple[list[RouteOut], dict[uuid.UUID, str]]:
    """Routes for the vehicles that were used, and the orders the solver dropped."""
    routes: list[RouteOut] = []
    for r in solution.routes:
        if not r.visits:
            continue
        route = RouteOut(
            vehicles[r.vehicle_index].id, r.start_s, r.end_s, r.distance_m, r.duration_s
        )
        for seq, v in enumerate(r.visits, start=1):
            route.stops.append(StopOut(servable[v.stop_index].id, seq, v.arrival_s, v.departure_s))
        routes.append(route)
    dropped = {servable[i].id: "no_room" for i in solution.dropped}
    return routes, dropped


def warnings_for(
    *,
    matrix_source: str,
    servable: list[OrderIn],
    snap_m: list[float] | None,
    unserved: dict[uuid.UUID, str],
    straight_paths: int = 0,
) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    if matrix_source != "osrm":
        out.append({
            "code": "straight_line",
            "level": "high",
            "message": "Road distances unavailable — routes are approximate",
        })  # fmt: skip
    elif straight_paths:
        # Distances came from roads, but some route lines couldn't be fetched.
        out.append({
            "code": "approximate_lines",
            "level": "high",
            "message": "Approximate route lines (road data unavailable)",
        })  # fmt: skip
    approx = sum(o.pin_status in ("pincode_fallback", "low_confidence") for o in servable)
    if approx:
        out.append({
            "code": "approximate_pins",
            "level": "info",
            "message": f"{approx} {'stop has' if approx == 1 else 'stops have'} approximate "
            "pins: check them under Orders → Needs review",
        })  # fmt: skip
    if snap_m:
        far = sum(d > SNAP_WARN_M for d in snap_m[1:])  # node 0 is the depot
        if far:
            out.append({
                "code": "far_from_road",
                "level": "info",
                "message": f"{far} {'stop is' if far == 1 else 'stops are'} more than "
                f"{SNAP_WARN_M} m from a road: the pin may be wrong",
            })  # fmt: skip
    if unserved:
        n = len(unserved)
        out.append({
            "code": "unserved",
            "level": "info",
            "message": f"{n} {'order' if n == 1 else 'orders'} couldn't be planned",
        })  # fmt: skip
    return out
