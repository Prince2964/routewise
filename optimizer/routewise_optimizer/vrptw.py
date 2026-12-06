"""Capacitated vehicle routing with time windows (CVRPTW), built on OR-Tools.

Pure: takes integer matrices (e.g. from `matrix_builder`) and returns routes; no I/O.

Units: distances in meters, times and durations in seconds, all ints. Clock times (time
windows, shifts, arrivals) are **seconds since midnight**, the same as `timeWindow` in
packages/shared. Convert floats with `routewise_optimizer.units`; this module rejects them.

Model:
- Cost = total distance (+ each used vehicle's `fixed_cost`, 0 by default) + the long-leg
  penalty (compactness, #49): a leg between two stops longer than
  `options.long_leg_threshold_m` costs `long_leg_penalty_pct`% extra per meter over the
  threshold. Legs to and from depots are exempt. The penalty is cost only: reported distances
  are always real meters. Time is a constraint here, not a cost.
- Capacity: sum of stop demands on a route <= vehicle capacity.
- Time: travel(i -> j) = service time at i + duration(i, j). Vehicles may wait (arrive early,
  start service when the window opens). Stop windows and vehicle shifts are hard constraints.
- Optional stops: every stop can be left unserved at `drop_penalty` (default: 10,000 km worth
  of distance, so stops are dropped only when they can't be fitted). `required=True` stops
  are never dropped; if one can't be served the result is `status="infeasible"`.
- Search: `options.solution_limit` stops it deterministically (the same problem gives the
  same routes on any machine); the time limit is a cap. `solve_multi` / `start_variants` +
  `best_of` run several first-solution starts and keep the one with the lowest cost.
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from concurrent.futures import Executor
from dataclasses import dataclass, field, replace
from typing import Literal

from ortools.constraint_solver import pywrapcp, routing_enums_pb2

DAY_S = 86_400
DEFAULT_DROP_PENALTY = 10_000_000  # meters of distance, i.e. 10,000 km
MAX_WAIT_S = DAY_S  # longest a vehicle may wait at one node

_FIRST = routing_enums_pb2.FirstSolutionStrategy.DESCRIPTOR.enum_values_by_name
_META = routing_enums_pb2.LocalSearchMetaheuristic.DESCRIPTOR.enum_values_by_name
_STATUS = {
    v.number: name
    for name, v in routing_enums_pb2.RoutingSearchStatus.DESCRIPTOR.enum_values_by_name.items()
}

FIRST_SOLUTION_STRATEGIES = tuple(n for n in _FIRST if n != "UNSET")
METAHEURISTICS = tuple(n for n in _META if n != "UNSET")


# --------------------------------------------------------------------------- problem


# #30: past this many stops, solutions come slower and the base solution limit (500, #49) ends
# the search too early (13-16% fewer km at 500 stops); 7/5 of it reaches 17-23% in under 25 s.
LARGE_PLAN_STOPS = 300


def solution_limit_for(stops: int, base: int) -> int:
    """The solution limit for a problem with this many stops (0 = none stays none)."""
    return base if base == 0 or stops <= LARGE_PLAN_STOPS else base * 7 // 5


@dataclass(frozen=True)
class Stop:
    node: int  # row/column of this stop in the matrices
    demand: int = 0
    service_s: int = 0
    time_window: tuple[int, int] | None = None  # (earliest, latest) start of service
    required: bool = False
    drop_penalty: int = DEFAULT_DROP_PENALTY
    id: str | None = None


@dataclass(frozen=True)
class Vehicle:
    capacity: int
    start_node: int
    end_node: int | None = None  # None: return to start_node
    shift: tuple[int, int] = (0, DAY_S)  # leave start no earlier / reach end no later
    fixed_cost: int = 0  # added to the cost if the vehicle is used
    id: str | None = None

    @property
    def end(self) -> int:
        return self.start_node if self.end_node is None else self.end_node


@dataclass(frozen=True)
class SolveOptions:
    time_limit_s: float = 10.0
    first_solution: str = "PATH_CHEAPEST_ARC"
    metaheuristic: str = "GUIDED_LOCAL_SEARCH"
    # Compactness (#49): stop-to-stop legs over the threshold cost this much extra, in % of
    # the meters over it (200 = the excess counts 3x). 0 turns it off.
    long_leg_threshold_m: int = 0
    long_leg_penalty_pct: int = 0
    # Stop after this many solutions (0: no limit). Unlike the time limit, it doesn't depend
    # on the machine or its load, so the same problem always gives the same routes; the time
    # limit is then only a safety cap (`VrpSolution.hit_time_limit` says when it was reached).
    solution_limit: int = 0


@dataclass(frozen=True)
class VrpProblem:
    distance_m: list[list[int]]
    duration_s: list[list[int]]
    stops: list[Stop]
    vehicles: list[Vehicle]
    options: SolveOptions = field(default_factory=SolveOptions)

    def __post_init__(self) -> None:
        _validate(self)


# --------------------------------------------------------------------------- solution


@dataclass(frozen=True)
class Visit:
    stop_index: int  # index into VrpProblem.stops
    stop_id: str | None
    node: int
    arrival_s: int  # service start (any waiting for the window happens before this)
    departure_s: int  # arrival_s + service_s
    load_after: int  # cumulative demand on the vehicle after this stop


@dataclass(frozen=True)
class Route:
    vehicle_index: int
    vehicle_id: str | None
    start_node: int
    end_node: int
    visits: list[Visit]
    start_s: int  # departure from start_node
    end_s: int  # arrival at end_node
    distance_m: int  # 0 for an unused vehicle (it doesn't move)
    duration_s: int  # end_s - start_s; 0 for an unused vehicle
    load: int


Status = Literal["ok", "infeasible", "timeout_no_solution"]


@dataclass(frozen=True)
class VrpSolution:
    status: Status
    routes: list[Route]  # one per vehicle, in vehicle order (empty visits = unused)
    dropped: list[int]  # indices into VrpProblem.stops left unserved
    total_distance_m: int
    vehicles_used: int
    objective: int | None
    solve_time_s: float
    message: str = ""
    # The search stopped at the time limit (not the solution limit): another run may differ.
    hit_time_limit: bool = False
    first_solution: str = ""  # the start this solution came from


# --------------------------------------------------------------------------- validation


def _int(name: str, value: object, minimum: int = 0) -> None:
    if not isinstance(value, int) or isinstance(value, bool):
        raise TypeError(
            f"{name} must be an int (meters / seconds), got {type(value).__name__}; "
            "convert with routewise_optimizer.units.to_meters / to_seconds"
        )
    if value < minimum:
        raise ValueError(f"{name} must be >= {minimum}, got {value}")


def _window(name: str, w: object) -> None:
    if not (isinstance(w, tuple) and len(w) == 2):
        raise ValueError(f"{name} must be a (start, end) tuple, got {w!r}")
    _int(f"{name}[0]", w[0])
    _int(f"{name}[1]", w[1])
    if w[0] > w[1]:
        raise ValueError(f"{name} starts after it ends: {w}")


def _validate(p: VrpProblem) -> None:
    n = len(p.distance_m)
    if n == 0:
        raise ValueError("matrices are empty")
    for label, m in (("distance_m", p.distance_m), ("duration_s", p.duration_s)):
        if len(m) != n or any(len(row) != n for row in m):
            raise ValueError(f"{label} must be a square {n}x{n} matrix")
        for i, row in enumerate(m):
            for j, v in enumerate(row):
                _int(f"{label}[{i}][{j}]", v)

    if not p.vehicles:
        raise ValueError("need at least one vehicle")
    depots: set[int] = set()
    for k, v in enumerate(p.vehicles):
        _int(f"vehicles[{k}].capacity", v.capacity)
        _int(f"vehicles[{k}].fixed_cost", v.fixed_cost)
        _window(f"vehicles[{k}].shift", v.shift)
        for label, node in (("start_node", v.start_node), ("end_node", v.end)):
            _int(f"vehicles[{k}].{label}", node)
            if node >= n:
                raise ValueError(f"vehicles[{k}].{label}={node} is outside the {n}x{n} matrix")
            depots.add(node)

    seen: dict[int, int] = {}
    for k, s in enumerate(p.stops):
        _int(f"stops[{k}].node", s.node)
        if s.node >= n:
            raise ValueError(f"stops[{k}].node={s.node} is outside the {n}x{n} matrix")
        if s.node in depots:
            raise ValueError(f"stops[{k}].node={s.node} is also a vehicle start/end depot")
        if s.node in seen:
            raise ValueError(f"stops[{seen[s.node]}] and stops[{k}] share node {s.node}")
        seen[s.node] = k
        _int(f"stops[{k}].demand", s.demand)
        _int(f"stops[{k}].service_s", s.service_s)
        _int(f"stops[{k}].drop_penalty", s.drop_penalty)
        if s.time_window is not None:
            _window(f"stops[{k}].time_window", s.time_window)

    # OR-Tools must visit every non-depot node, so every matrix row needs a stop.
    orphans = sorted(set(range(n)) - depots - set(seen))
    if orphans:
        raise ValueError(f"matrix nodes {orphans[:10]} are neither a stop nor a depot")

    o = p.options
    if not o.time_limit_s > 0:
        raise ValueError("options.time_limit_s must be > 0")
    if o.first_solution not in FIRST_SOLUTION_STRATEGIES:
        raise ValueError(
            f"unknown first_solution {o.first_solution!r}; one of {FIRST_SOLUTION_STRATEGIES}"
        )
    if o.metaheuristic not in METAHEURISTICS:
        raise ValueError(f"unknown metaheuristic {o.metaheuristic!r}; one of {METAHEURISTICS}")
    _int("options.long_leg_threshold_m", o.long_leg_threshold_m)
    _int("options.solution_limit", o.solution_limit)
    _int("options.long_leg_penalty_pct", o.long_leg_penalty_pct)
    if o.long_leg_threshold_m < 0 or o.long_leg_penalty_pct < 0:
        raise ValueError("options.long_leg_threshold_m and long_leg_penalty_pct must be >= 0")


# --------------------------------------------------------------------------- solve


def arc_costs(p: VrpProblem) -> list[list[int]]:
    """The solver's arc costs: real meters, plus the long-leg penalty between two stops
    (integer maths: excess * pct // 100). The same matrix when the penalty is off."""
    t, pct = p.options.long_leg_threshold_m, p.options.long_leg_penalty_pct
    if not pct:
        return p.distance_m
    stop_nodes = {s.node for s in p.stops}
    return [
        [
            d + (d - t) * pct // 100 if d > t and i in stop_nodes and j in stop_nodes else d
            for j, d in enumerate(row)
        ]
        for i, row in enumerate(p.distance_m)
    ]


def solve(problem: VrpProblem) -> VrpSolution:
    p = problem
    n = len(p.distance_m)
    num_v = len(p.vehicles)
    started = time.perf_counter()

    manager = pywrapcp.RoutingIndexManager(
        n, num_v, [v.start_node for v in p.vehicles], [v.end for v in p.vehicles]
    )
    routing = pywrapcp.RoutingModel(manager)

    stop_at = {s.node: k for k, s in enumerate(p.stops)}
    service = [0] * n
    demand = [0] * n
    for s in p.stops:
        service[s.node] = s.service_s
        demand[s.node] = s.demand

    # Cost: distance, plus the long-leg penalty between stops.
    cost_m = arc_costs(p)

    def cost_cb(i: int, j: int) -> int:
        return cost_m[manager.IndexToNode(i)][manager.IndexToNode(j)]

    routing.SetArcCostEvaluatorOfAllVehicles(routing.RegisterTransitCallback(cost_cb))
    for k, v in enumerate(p.vehicles):
        if v.fixed_cost:
            routing.SetFixedCostOfVehicle(v.fixed_cost, k)

    # Capacity.
    def demand_cb(i: int) -> int:
        return demand[manager.IndexToNode(i)]

    routing.AddDimensionWithVehicleCapacity(
        routing.RegisterUnaryTransitCallback(demand_cb),
        0,
        [v.capacity for v in p.vehicles],
        True,
        "Capacity",
    )

    # Time: service at the origin + travel. Waiting is slack.
    def time_cb(i: int, j: int) -> int:
        a, b = manager.IndexToNode(i), manager.IndexToNode(j)
        return service[a] + p.duration_s[a][b]

    horizon = max(
        [v.shift[1] for v in p.vehicles]
        + [s.time_window[1] for s in p.stops if s.time_window is not None]
    )
    routing.AddDimension(
        routing.RegisterTransitCallback(time_cb), MAX_WAIT_S, horizon, False, "Time"
    )
    tdim = routing.GetDimensionOrDie("Time")

    for s in p.stops:
        index = manager.NodeToIndex(s.node)
        if s.time_window is not None:
            tdim.CumulVar(index).SetRange(*s.time_window)
        if not s.required:
            routing.AddDisjunction([index], s.drop_penalty)

    for k, v in enumerate(p.vehicles):
        tdim.CumulVar(routing.Start(k)).SetRange(*v.shift)
        tdim.CumulVar(routing.End(k)).SetRange(*v.shift)

    # Pick tight times once routes are fixed. Order matters (the finalizer fixes them in this
    # order): first serve every stop as early as possible (the earliest-start schedule is
    # unique, so the order among stops doesn't matter), then leave the depot as late as that
    # schedule allows (no pointless waiting), then get back as early as possible.
    # Maximizing the departure first would push every service to the end of its window.
    for s in p.stops:
        routing.AddVariableMinimizedByFinalizer(tdim.CumulVar(manager.NodeToIndex(s.node)))
    for k in range(num_v):
        routing.AddVariableMaximizedByFinalizer(tdim.CumulVar(routing.Start(k)))
    for k in range(num_v):
        routing.AddVariableMinimizedByFinalizer(tdim.CumulVar(routing.End(k)))

    params = pywrapcp.DefaultRoutingSearchParameters()
    params.first_solution_strategy = _FIRST[p.options.first_solution].number
    params.local_search_metaheuristic = _META[p.options.metaheuristic].number
    time_limit_ms = max(1, int(p.options.time_limit_s * 1000))
    params.time_limit.FromMilliseconds(time_limit_ms)
    if p.options.solution_limit:
        params.solution_limit = p.options.solution_limit

    assignment = routing.SolveWithParameters(params)
    elapsed = time.perf_counter() - started
    # OR-Tools doesn't say which limit stopped it. Without a solution limit, the time limit
    # always does; with one, being within 2% of the time limit means the cap was reached.
    hit_time_limit = not p.options.solution_limit or elapsed * 1000 >= 0.98 * time_limit_ms

    if assignment is None:
        code = _STATUS.get(routing.status(), "?")
        timed_out = code == "ROUTING_FAIL_TIMEOUT"
        required = [k for k, s in enumerate(p.stops) if s.required]
        return VrpSolution(
            status="timeout_no_solution" if timed_out else "infeasible",
            routes=[],
            dropped=[],
            total_distance_m=0,
            vehicles_used=0,
            objective=None,
            solve_time_s=elapsed,
            hit_time_limit=hit_time_limit,
            first_solution=p.options.first_solution,
            message=(
                f"no solution found ({code})"
                + (f"; required stops {required[:10]} may not fit" if required else "")
            ),
        )

    routes: list[Route] = []
    served: set[int] = set()
    for k, v in enumerate(p.vehicles):
        index = routing.Start(k)
        start_s = assignment.Value(tdim.CumulVar(index))
        visits: list[Visit] = []
        dist = load = 0
        while not routing.IsEnd(index):
            nxt = assignment.Value(routing.NextVar(index))
            dist += p.distance_m[manager.IndexToNode(index)][manager.IndexToNode(nxt)]
            if not routing.IsEnd(nxt):
                node = manager.IndexToNode(nxt)
                si = stop_at[node]
                stop = p.stops[si]
                load += stop.demand
                arrival = assignment.Value(tdim.CumulVar(nxt))
                visits.append(Visit(si, stop.id, node, arrival, arrival + stop.service_s, load))
                served.add(si)
            index = nxt
        end_s = assignment.Value(tdim.CumulVar(index))
        used = bool(visits)
        routes.append(
            Route(
                vehicle_index=k,
                vehicle_id=v.id,
                start_node=v.start_node,
                end_node=v.end,
                visits=visits,
                start_s=start_s,
                end_s=end_s,
                distance_m=dist if used else 0,
                duration_s=end_s - start_s if used else 0,
                load=load,
            )
        )

    return VrpSolution(
        status="ok",
        routes=routes,
        dropped=[k for k in range(len(p.stops)) if k not in served],
        total_distance_m=sum(r.distance_m for r in routes),
        vehicles_used=sum(1 for r in routes if r.visits),
        objective=assignment.ObjectiveValue(),
        solve_time_s=elapsed,
        hit_time_limit=hit_time_limit,
        first_solution=p.options.first_solution,
    )


# --------------------------------------------------------------------------- multi-start

# The starts, in order: start k uses STARTS[k] (the problem's own first_solution is ignored
# when there's more than one start). Each start is deterministic, so with a solution limit the
# same problem always gives the same plan. Order matters for ties (the earlier start wins).
STARTS = ("PATH_CHEAPEST_ARC", "SAVINGS", "PARALLEL_CHEAPEST_INSERTION")


def start_variants(problem: VrpProblem, starts: int) -> list[VrpProblem]:
    """One problem per start. One start: the problem unchanged."""
    if not 1 <= starts <= len(STARTS):
        raise ValueError(f"starts must be between 1 and {len(STARTS)}, got {starts}")
    if starts == 1:
        return [problem]
    return [
        replace(problem, options=replace(problem.options, first_solution=fs))
        for fs in STARTS[:starts]
    ]


def best_of(solutions: Sequence[VrpSolution]) -> VrpSolution:
    """The cheapest solution by the solver's own cost (objective: km + penalties + van
    costs + dropped stops), ties to the earlier start. Solutions without one (no solution
    found) only win when none has one; `solve_time_s` is the slowest start's."""
    if not solutions:
        raise ValueError("no solutions")
    found = [(s.objective, k) for k, s in enumerate(solutions) if s.objective is not None]
    best = solutions[min(found)[1] if found else 0]
    return replace(
        best,
        solve_time_s=max(s.solve_time_s for s in solutions),
        hit_time_limit=any(s.hit_time_limit for s in solutions),
    )


def solve_multi(problem: VrpProblem, starts: int, executor: Executor | None = None) -> VrpSolution:
    """Solve from each start (in parallel on `executor`, else one after another) and keep
    the cheapest. The API runs the starts in its own process pool instead, with the same
    `start_variants` and `best_of`."""
    variants = start_variants(problem, starts)
    run = executor.map if executor is not None else map
    return best_of(list(run(solve, variants)))
