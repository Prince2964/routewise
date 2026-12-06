"""`python -m routewise_optimizer.bench`: OR-Tools CVRPTW vs nearest neighbour on Delhi NCR.

By default it uses the committed 200-stop dataset and its saved OSRM matrix, so it runs without
OSRM. `--stops/--vehicles/--seed` generate a dataset on the fly (matrix from OSRM by default).
`--write-data` regenerates the committed dataset and its matrix (needs OSRM).
`--van-cost-km` / `--long-leg-threshold-m` / `--long-leg-penalty-pct` set the solver's van cost
and compactness penalty (#49); `--starts` / `--solution-limit` the multi-start and deterministic
search. All are off by default; `--production` uses the API's defaults (`PRODUCTION`). Every row
reports compactness too.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from typing import Any

from routewise_optimizer.baseline import nearest_neighbour
from routewise_optimizer.bench import dataset as ds
from routewise_optimizer.bench import matrix as mx
from routewise_optimizer.checks import check_solution
from routewise_optimizer.compactness import measure
from routewise_optimizer.matrix_builder import Matrix
from routewise_optimizer.units import to_meters
from routewise_optimizer.vrptw import (
    FIRST_SOLUTION_STRATEGIES,
    METAHEURISTICS,
    SolveOptions,
    VrpProblem,
    VrpSolution,
    solution_limit_for,
    solve,
    solve_multi,
)

DEFAULT_TIME_LIMIT_S = 20.0

# The API's solver defaults (api/app/config.py; an API test checks they match), for
# `--production`: 3 starts, each stopped at 500 solutions (700 above 300 stops, #30:
# `solution_limit_for`); a van-day is worth 225 km (Rs 1,800
# at Rs 8/km); stop-to-stop legs over 3.5 km cost +600% of the excess (it counts 7x).
PRODUCTION = {
    "starts": 3,
    "solution_limit": 500,
    "van_cost_km": 225.0,
    "long_leg_threshold_m": 3500,
    "long_leg_penalty_pct": 600,
}


def _summary(
    method: str, problem: VrpProblem, sol: VrpSolution, dataset: dict[str, Any], m: Matrix
) -> dict[str, Any]:
    c = measure(sol, ds.points(dataset), m.distance_m)
    return {
        "method": method,
        "status": sol.status,
        "solve_time_s": round(sol.solve_time_s, 3),
        "total_km": round(sol.total_distance_m / 1000, 1),
        "total_distance_m": sol.total_distance_m,
        "vehicles_used": sol.vehicles_used,
        "unserved": len(sol.dropped),
        "violations": check_solution(problem, sol),
        "start": sol.first_solution,
        "hit_time_limit": sol.hit_time_limit,
        "compactness": {
            "avg_span_km": round(c.avg_span_m / 1000, 1),
            "max_span_km": round(c.max_span_m / 1000, 1),
            "longest_leg_km": round(c.longest_leg_m / 1000, 1),
            "legs_over_5km": c.legs_over_5km,
            "mixing_pct": c.mixing_pct,
        },
    }


def run(
    dataset: dict[str, Any],
    m: Matrix,
    options: SolveOptions,
    van_cost_m: int = 0,
    starts: int = 1,
) -> dict[str, Any]:
    """Solve the dataset with both methods on the same matrix and compare them. With more
    than one start, the starts run in parallel processes and the cheapest wins."""
    problem = ds.to_problem(dataset, m.distance_m, m.duration_s, options)
    if van_cost_m:
        problem = replace(
            problem, vehicles=[replace(v, fixed_cost=van_cost_m) for v in problem.vehicles]
        )
    baseline = _summary("nearest neighbour", problem, nearest_neighbour(problem), dataset, m)
    if starts > 1:
        with ProcessPoolExecutor(starts) as pool:
            sol = solve_multi(problem, starts, pool)
    else:
        sol = solve(problem)
    solver = _summary("OR-Tools CVRPTW", problem, sol, dataset, m)
    nn_m = baseline["total_distance_m"]
    return {
        "dataset": dataset["name"],
        "stops": len(dataset["stops"]),
        "vehicles": len(dataset["vehicles"]),
        "matrix": m.source,
        "options": {
            "time_limit_s": options.time_limit_s,
            "first_solution": options.first_solution,
            "metaheuristic": options.metaheuristic,
            "van_cost_km": van_cost_m / 1000,
            "long_leg_threshold_m": options.long_leg_threshold_m,
            "long_leg_penalty_pct": options.long_leg_penalty_pct,
            "solution_limit": options.solution_limit,
            "starts": starts,
        },
        "baseline": baseline,
        "solver": solver,
        "saving_pct": round(100 * (1 - solver["total_distance_m"] / nn_m), 1) if nn_m else None,
        # A km saving only counts if the solver didn't get it by leaving more stops unserved.
        "serves_at_least_as_many": solver["unserved"] <= baseline["unserved"],
    }


def format_report(r: dict[str, Any]) -> str:
    o = r["options"]
    lines = [
        (
            f"Delhi NCR benchmark: {r['dataset']} ({r['stops']} stops, "
            f"{r['vehicles']} vehicles), {r['matrix']} matrix"
        ),
        (
            f"Solver: {o['metaheuristic']}, time limit {o['time_limit_s']:g} s, "
            + (
                f"{o['starts']} starts (best: {r['solver']['start']})"
                if o["starts"] > 1
                else f"start {o['first_solution']}"
            )
            + (f", solution limit {o['solution_limit']}" if o["solution_limit"] else "")
            + (" (time limit reached)" if r["solver"]["hit_time_limit"] else "")
        ),
        (
            f"Van cost {o['van_cost_km']:g} km; long legs over {o['long_leg_threshold_m']} m "
            f"+{o['long_leg_penalty_pct']}%"
        ),
        "",
        (
            f"{'method':<20}{'time (s)':>10}{'total km':>11}{'vehicles':>10}{'unserved':>10}"
            f"{'avg span':>10}{'long leg':>10}{'mixing':>8}  check"
        ),
    ]
    for row in (r["baseline"], r["solver"]):
        check = "ok" if not row["violations"] and row["status"] == "ok" else "FAIL"
        c = row["compactness"]
        lines.append(
            f"{row['method']:<20}{row['solve_time_s']:>10.2f}{row['total_km']:>11.1f}"
            f"{row['vehicles_used']:>10}{row['unserved']:>10}{c['avg_span_km']:>9.1f}k"
            f"{c['longest_leg_km']:>9.1f}k{c['mixing_pct']:>7.1f}%  {check}"
        )
    lines.append("")
    if r["saving_pct"] is not None:
        stops_note = (
            "while serving at least as many stops"
            if r["serves_at_least_as_many"]
            else "BUT it leaves more stops unserved, so the comparison doesn't hold"
        )
        lines.append(
            f"Solver uses {r['saving_pct']:.1f}% fewer km than nearest neighbour, {stops_note}."
        )
    for row in (r["baseline"], r["solver"]):
        for v in row["violations"][:10]:
            lines.append(f"{row['method']}: {v}")
    return "\n".join(lines)


def _parser() -> argparse.ArgumentParser:
    a = argparse.ArgumentParser(prog="python -m routewise_optimizer.bench", description=__doc__)
    a.add_argument("--time-limit", type=float, default=DEFAULT_TIME_LIMIT_S, help="solver seconds")
    a.add_argument(
        "--first-solution", default=SolveOptions.first_solution, choices=FIRST_SOLUTION_STRATEGIES
    )
    a.add_argument("--metaheuristic", default=SolveOptions.metaheuristic, choices=METAHEURISTICS)
    a.add_argument("--stops", type=int, help="generate a dataset with this many stops")
    a.add_argument("--vehicles", type=int, help="generate a dataset with this many vehicles")
    a.add_argument("--seed", type=int, help="generate a dataset with this seed")
    a.add_argument(
        "--matrix",
        choices=("saved", "osrm", "haversine"),
        help="saved: the committed OSRM matrix (default for the committed dataset); "
        "osrm: build live (default for generated datasets); haversine: estimate",
    )
    a.add_argument("--osrm-url", default=mx.DEFAULT_OSRM_URL)
    a.add_argument("--json", action="store_true", help="print the results as JSON")
    a.add_argument(
        "--van-cost-km", type=float, default=0.0, help="each used van costs this many km (e.g. 225)"
    )
    a.add_argument("--long-leg-threshold-m", type=int, default=0)
    a.add_argument("--long-leg-penalty-pct", type=int, default=0, help="e.g. 200 (0 = off)")
    a.add_argument("--starts", type=int, default=1, help="first-solution starts (1-3)")
    a.add_argument(
        "--solution-limit", type=int, default=0, help="stop each start after N solutions"
    )
    a.add_argument(
        "--production",
        action="store_true",
        help="the API's defaults: " + ", ".join(f"{k}={v}" for k, v in PRODUCTION.items()),
    )
    a.add_argument(
        "--dataset",
        help="a committed dataset by name, with its saved matrix (e.g. delhi_ncr_500, #30)",
    )
    a.add_argument(
        "--write-data",
        action="store_true",
        help="regenerate a committed dataset and its OSRM matrix (the 200-stop one, or "
        "--stops/--vehicles/--seed), then exit",
    )
    return a


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.production:
        for k, v in PRODUCTION.items():
            setattr(args, k, v)

    if args.write_data:
        dataset = ds.generate(
            seed=ds.DEFAULT_SEED if args.seed is None else args.seed,
            n_stops=args.stops or ds.DEFAULT_STOPS,
            n_vehicles=args.vehicles or ds.DEFAULT_VEHICLES,
        )
        m = mx.build(dataset, args.osrm_url)
        if m.source != "osrm":
            print(f"OSRM not reachable at {args.osrm_url}; nothing written", file=sys.stderr)
            return 2
        print(ds.save(dataset))
        print(mx.save(dataset, m))
        return 0

    generated = any(x is not None for x in (args.stops, args.vehicles, args.seed))
    if args.dataset:
        generated = False
        dataset = ds.load(args.dataset)
    elif generated:
        dataset = ds.generate(
            seed=ds.DEFAULT_SEED if args.seed is None else args.seed,
            n_stops=args.stops or ds.DEFAULT_STOPS,
            n_vehicles=args.vehicles or ds.DEFAULT_VEHICLES,
        )
    else:
        dataset = ds.load()

    source = args.matrix or ("osrm" if generated else "saved")
    if source == "saved":
        if generated:
            print("--matrix saved only works with the committed dataset", file=sys.stderr)
            return 2
        m = mx.load(dataset)
    else:
        m = mx.build(dataset, args.osrm_url if source == "osrm" else None)
        if source == "osrm" and m.source != "osrm":
            print(
                f"warning: OSRM not reachable at {args.osrm_url}; using haversine", file=sys.stderr
            )

    if args.production:
        args.solution_limit = solution_limit_for(len(dataset["stops"]), args.solution_limit)
    options = SolveOptions(
        time_limit_s=args.time_limit,
        first_solution=args.first_solution,
        metaheuristic=args.metaheuristic,
        long_leg_threshold_m=args.long_leg_threshold_m,
        long_leg_penalty_pct=args.long_leg_penalty_pct,
        solution_limit=args.solution_limit,
    )
    result = run(
        dataset, m, options, van_cost_m=to_meters(args.van_cost_km * 1000), starts=args.starts
    )
    print(json.dumps(result, indent=2) if args.json else format_report(result))

    ok = all(
        not row["violations"] and row["status"] == "ok"
        for row in (result["baseline"], result["solver"])
    )
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
