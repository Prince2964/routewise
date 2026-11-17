"""Independent validation of a VrpSolution against its VrpProblem.

Recomputes every route from the problem data instead of trusting the solver, so tests and the
benchmark can catch modelling bugs. Pure; no OR-Tools.
"""

from __future__ import annotations

from routewise_optimizer.vrptw import VrpProblem, VrpSolution


def check_solution(problem: VrpProblem, solution: VrpSolution) -> list[str]:
    """Return a list of violations (empty when the solution is valid)."""
    p, s = problem, solution
    errors: list[str] = []
    if s.status != "ok":
        return [f"status is {s.status!r}: {s.message}"]

    if len(s.routes) != len(p.vehicles):
        errors.append(f"{len(s.routes)} routes for {len(p.vehicles)} vehicles")

    # Every stop served exactly once or dropped, never both.
    count = [0] * len(p.stops)
    for r in s.routes:
        for v in r.visits:
            count[v.stop_index] += 1
    for k, c in enumerate(count):
        if c > 1:
            errors.append(f"stop {k} served {c} times")
    dropped = set(s.dropped)
    if len(dropped) != len(s.dropped):
        errors.append("dropped list has duplicates")
    for k in range(len(p.stops)):
        if (count[k] == 1) == (k in dropped):
            errors.append(f"stop {k} is {'both served and dropped' if count[k] else 'missing'}")
        if k in dropped and p.stops[k].required:
            errors.append(f"required stop {k} was dropped")

    total = 0
    for r in s.routes:
        veh = p.vehicles[r.vehicle_index]
        tag = f"vehicle {r.vehicle_index}"
        if (r.start_node, r.end_node) != (veh.start_node, veh.end):
            errors.append(f"{tag}: route depots {r.start_node}->{r.end_node} don't match vehicle")
        if not r.visits:
            if r.distance_m != 0 or r.load != 0:
                errors.append(f"{tag}: unused but reports distance/load")
            continue

        shift_start, shift_end = veh.shift
        if r.start_s < shift_start:
            errors.append(f"{tag}: leaves at {r.start_s} before shift start {shift_start}")

        prev_node, ready_at, load, dist = veh.start_node, r.start_s, 0, 0
        for v in r.visits:
            stop = p.stops[v.stop_index]
            if v.node != stop.node:
                errors.append(f"{tag}: visit node {v.node} != stop {v.stop_index} node {stop.node}")
            earliest = ready_at + p.duration_s[prev_node][stop.node]
            if v.arrival_s < earliest:
                errors.append(
                    f"{tag}: arrives at stop {v.stop_index} at {v.arrival_s}, "
                    f"but can't be there before {earliest}"
                )
            if stop.time_window is not None:
                a, b = stop.time_window
                if not a <= v.arrival_s <= b:
                    errors.append(
                        f"{tag}: stop {v.stop_index} served at {v.arrival_s}, window [{a}, {b}]"
                    )
            if v.departure_s != v.arrival_s + stop.service_s:
                errors.append(f"{tag}: stop {v.stop_index} departure != arrival + service")
            load += stop.demand
            if v.load_after != load:
                errors.append(f"{tag}: stop {v.stop_index} load_after {v.load_after} != {load}")
            dist += p.distance_m[prev_node][stop.node]
            prev_node, ready_at = stop.node, v.departure_s

        if load > veh.capacity:
            errors.append(f"{tag}: load {load} exceeds capacity {veh.capacity}")
        if r.load != load:
            errors.append(f"{tag}: route load {r.load} != {load}")
        back = ready_at + p.duration_s[prev_node][veh.end]
        if r.end_s < back:
            errors.append(f"{tag}: ends at {r.end_s}, but can't be back before {back}")
        if r.end_s > shift_end:
            errors.append(f"{tag}: ends at {r.end_s} after shift end {shift_end}")
        dist += p.distance_m[prev_node][veh.end]
        if r.distance_m != dist:
            errors.append(f"{tag}: distance {r.distance_m} != recomputed {dist}")
        if r.duration_s != r.end_s - r.start_s:
            errors.append(f"{tag}: duration_s != end_s - start_s")
        total += dist

    if s.total_distance_m != total:
        errors.append(f"total_distance_m {s.total_distance_m} != recomputed {total}")
    used = sum(1 for r in s.routes if r.visits)
    if s.vehicles_used != used:
        errors.append(f"vehicles_used {s.vehicles_used} != {used}")
    return errors
