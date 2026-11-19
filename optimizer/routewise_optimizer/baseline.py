"""Nearest-neighbour baseline: what a dispatcher planning by hand ("next nearest drop") would do.

Used by the benchmark and by the API to report km saved (#13).

Vehicles are filled one at a time. From its current node, a vehicle goes to the nearest (by
distance) unserved stop it can still serve:

- the stop's demand fits in the remaining capacity,
- it can start service before the stop's window closes (waiting if it arrives early),
- after serving it, it can still reach its end depot before the shift ends.

When no stop qualifies, the vehicle returns to its end depot and the next vehicle starts. Stops
left at the end are dropped. Same input and output types as `vrptw.solve`, so the result can go
through `checks.check_solution`. Pure; no I/O.
"""

from __future__ import annotations

import time

from routewise_optimizer.vrptw import Route, Visit, VrpProblem, VrpSolution


def nearest_neighbour(problem: VrpProblem) -> VrpSolution:
    p = problem
    started = time.perf_counter()
    unserved = set(range(len(p.stops)))
    routes: list[Route] = []

    for k, veh in enumerate(p.vehicles):
        shift_start, shift_end = veh.shift
        node, ready_at, load, dist = veh.start_node, shift_start, 0, 0
        visits: list[Visit] = []
        while True:
            best: tuple[tuple[int, int], int, int] | None = None  # ((dist, stop), stop, arrival)
            for si in unserved:
                stop = p.stops[si]
                if load + stop.demand > veh.capacity:
                    continue
                arrival = ready_at + p.duration_s[node][stop.node]
                if stop.time_window is not None:
                    opens, closes = stop.time_window
                    if arrival > closes:
                        continue
                    arrival = max(arrival, opens)
                back = arrival + stop.service_s + p.duration_s[stop.node][veh.end]
                if back > shift_end:
                    continue
                key = (p.distance_m[node][stop.node], si)  # ties: lowest stop index
                if best is None or key < best[0]:
                    best = (key, si, arrival)
            if best is None:
                break
            _, si, arrival = best
            stop = p.stops[si]
            load += stop.demand
            dist += p.distance_m[node][stop.node]
            visits.append(Visit(si, stop.id, stop.node, arrival, arrival + stop.service_s, load))
            unserved.discard(si)
            node, ready_at = stop.node, arrival + stop.service_s

        if visits:
            dist += p.distance_m[node][veh.end]
            end_s = ready_at + p.duration_s[node][veh.end]
        else:
            dist, end_s = 0, shift_start
        routes.append(
            Route(
                vehicle_index=k,
                vehicle_id=veh.id,
                start_node=veh.start_node,
                end_node=veh.end,
                visits=visits,
                start_s=shift_start,
                end_s=end_s,
                distance_m=dist,
                duration_s=end_s - shift_start,
                load=load,
            )
        )

    dropped = sorted(unserved)
    total = sum(r.distance_m for r in routes)
    used = [r for r in routes if r.visits]
    missing_required = [si for si in dropped if p.stops[si].required]
    return VrpSolution(
        status="infeasible" if missing_required else "ok",
        routes=routes,
        dropped=dropped,
        total_distance_m=total,
        vehicles_used=len(used),
        objective=(
            total
            + sum(p.vehicles[r.vehicle_index].fixed_cost for r in used)
            + sum(p.stops[si].drop_penalty for si in dropped)
        ),
        solve_time_s=time.perf_counter() - started,
        message=(
            f"nearest neighbour could not serve required stops {missing_required[:10]}"
            if missing_required
            else ""
        ),
    )
