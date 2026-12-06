# Optimizer benchmark: Delhi NCR

The Phase 0 exit criterion (see [docs/ROADMAP.md](../docs/ROADMAP.md)) is that the 200-stop /
10-vehicle Delhi NCR benchmark solves in **under 30 s** with **at least 15% fewer km** than a
nearest-neighbour baseline. The stretch goal is 500 stops / 20 vehicles with the same targets.

```sh
cd optimizer
python -m routewise_optimizer.bench                 # committed dataset + saved OSRM matrix
python -m routewise_optimizer.bench --json          # same, as JSON
python -m routewise_optimizer.bench --stops 500 --vehicles 20   # stretch; matrix from live OSRM
python -m routewise_optimizer.bench --write-data    # regenerate dataset + matrix (needs OSRM)
python -m routewise_optimizer.bench --production    # the API's solver settings (#49, below)
python -m routewise_optimizer.bench --dataset delhi_ncr_500 --production --time-limit 25   # #30
```

## Results

Run on 2026-11-17, committed dataset `delhi_ncr_200` with its saved OSRM matrix. Both methods
use the same matrix, and both solutions pass `check_solution`.

| Method | Time limit | Solve time | Total km | Vehicles | Unserved | Fewer km |
|---|---|---|---|---|---|---|
| Nearest neighbour | none | 0.01 s | 954.2 | 10 | 2 | none (baseline) |
| OR-Tools CVRPTW | 2 s | 2.0 s | 655.1 | 9 | 0 | 31.3% |
| OR-Tools CVRPTW | 15 s | 15.0 s | 629.7 | 9 | 0 | 34.0% |
| OR-Tools CVRPTW | 20 s (default) | 20.0 s | 629.7 | 9 | 0 | **34.0%** |

**The target is met:** the solver beats it after 2 s of search. It also serves the 2 stops the
baseline couldn't fit, using one van fewer. The solver uses guided local search, which runs until
its time limit, so its solve time is just the time limit.

## Compact routes (#49)

Dispatchers expect each van to cover one compact area. Today's solver minimizes km only, so it
interleaves routes when that saves a few km (the demo's R3 zigzagged across Delhi). Since #49,
the API solves with these settings, which `--production` reproduces (`PRODUCTION` in
[`bench/__main__.py`](routewise_optimizer/bench/__main__.py); an API test checks they match
`api/app/config.py`):

- **Long-leg penalty:** a leg between two stops longer than 3.5 km costs +600% of the excess
  (it counts 7x). Legs to and from the depot are exempt. It's cost only: km are always real.
- **Van cost:** each used van costs a van-day in km: the org's cost per van-day over its cost
  per km (Rs 1,800 / Rs 8 = 225 km by default). Without it, the penalty buys compactness with
  extra vans.
- **3 starts in parallel** (`PATH_CHEAPEST_ARC`, `SAVINGS`, `PARALLEL_CHEAPEST_INSERTION`); the
  cheapest by the solver's cost wins.
- **Solution limit 500 per start.** The search stops after 500 solutions rather than at a time,
  so the same plan always gives the same routes. The time limit (30 s for 200 stops in the API)
  is a cap; when it's hit, the job result says so (`hitTimeLimit`).

**Target** (#49): average route span (spread) at least 20% lower than today, at most +3% km, no
more vans and no more unserved stops. **Met on all three datasets:**

| Dataset | Method | Time | Total km | vs today | Vans | Unserved | Avg span | vs today | Max span | Longest leg | Legs > 5 km | Mixing |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| seed 5 (committed) | Nearest neighbour | 0.0 s | 954.2 | | 10 | 2 | 19.1 km | | 40.8 km | 35.3 km | 27 | 39.4% |
| | Today (distance only, 20 s) | 20.0 s | 629.7 | | 9 | 0 | 13.3 km | | 20.9 km | 19.1 km | 18 | 17.0% |
| | **#49 (`--production`)** | 12.3 s | **643.9** | **+2.3%** | 9 | 0 | **8.8 km** | **−34%** | 15.0 km | **12.5 km** | 8 | 9.5% |
| seed 11 | Nearest neighbour | 0.0 s | 843.1 | | 10 | 7 | 19.3 km | | 33.5 km | 32.1 km | 25 | 37.3% |
| | Today | 20.0 s | 662.6 | | 9 | 0 | 14.9 km | | 20.4 km | 23.1 km | 23 | 24.5% |
| | **#49** | 15.1 s | **666.8** | **+0.6%** | 9 | 0 | **10.7 km** | **−28%** | 21.0 km | **14.2 km** | 13 | 21.0% |
| seed 23 | Nearest neighbour | 0.0 s | 899.3 | | 10 | 8 | 17.9 km | | 40.4 km | 29.1 km | 26 | 37.5% |
| | Today | 20.0 s | 652.0 | | 9 | 0 | 16.3 km | | 32.8 km | 24.3 km | 25 | 20.5% |
| | **#49** | 11.1 s | **624.4** | **−4.2%** | 9 | 0 | **9.0 km** | **−45%** | 17.0 km | **10.0 km** | 12 | 15.0% |

Seeds 11 and 23 are generated with `--seed` and use live OSRM matrices. **Span** is the largest
straight-line distance between two stops on the same route. **Mixing** is the share of stops
whose nearest stop is on another route, a proxy for overlap. Times are wall-clock with the 3
starts running in parallel. The #49 rows are reproducible: no start hit the time limit, and a
rerun gives the same routes. Today's rows stop at a time, so they vary by about ±1% km.

**Choosing the setting:** these combinations were measured on the three datasets above, each
with the van cost and 3 starts, and the full table is in #51:

- **Threshold 3 km, +200%:** used 8 vans on seed 5, for +6.7% km with no lower spread.
- **+400%:** cut spread by 34–43% but cost +5.3% km on seed 5.
- **3.5 km, +600%:** passes on every dataset with the most room on km (at most +2.3%), and its
  longest leg is at most 14.2 km.

**The van cost alone makes routes less compact:** fewer vans, each covering more ground (spread
+17% on seed 5). Stronger penalties and a stop-to-centroid penalty are left for after pilot
feedback (#51).

**At 500 stops / 20 vans the solution limit is too short** (seed 5, live OSRM; #30):

| Method | Time | Total km | vs today | Vans | Unserved | Avg span | Longest leg | Legs > 5 km | Mixing |
|---|---|---|---|---|---|---|---|---|---|
| Nearest neighbour | 0.1 s | 1,409.4 | | 20 | 15 | 11.3 km | 28.7 km | 28 | 44.5% |
| Today (distance only, 60 s) | 60.0 s | 1,113.3 | | 17 | 0 | 12.4 km | 20.9 km | 34 | 29.2% |
| #49 (`--production`, 60 s cap) | 9.8 s | 1,191.6 | +7.0% | 17 | 0 | 7.4 km | 35.3 km | 10 | 22.6% |

500 solutions take under 10 s at this size, so the search stops long before the 60 s the API
allows. Spread is 40% lower, but km are 7% higher and one leg is 35 km. It still saves 15.5%
against nearest neighbour. Scaling the solution limit with problem size belongs with #30.

In CI, `test_acceptance_compact_routes` (marker `bench`) runs `--production`'s settings on the
committed set (about 15 s) and checks the target, that the time limit wasn't hit, and that no
leg between stops is over 13 km.

### Stretch: 500 stops / 20 vehicles (not met)

Generated with seed 5. The matrix was built live from OSRM.

| Method | Time limit | Total km | Vehicles | Unserved | Fewer km |
|---|---|---|---|---|---|
| Nearest neighbour | none | 1,409.4 | 20 | 15 | none (baseline) |
| OR-Tools, `PATH_CHEAPEST_ARC` | 20 s | 1,371.9 | 20 | 0 | 2.7% |
| OR-Tools, `PARALLEL_CHEAPEST_INSERTION` | 25 s | 1,233.4 | 16 | 0 | 12.5% |
| OR-Tools, `PATH_CHEAPEST_ARC` | 60 s | 1,114.3 | 17 | 0 | 20.9% |

At this size the search runs out of time: it gets past 15% only with about 60 s. The baseline
also leaves 15 stops unserved, and the solver's km include serving them, so the comparison
favours the baseline. Ways to close the gap later: start from a better first solution, use
more than one search worker, or tune the time limit per problem size.

## Setup

| | |
|---|---|
| CPU | AMD Ryzen 5 7640HS (6 cores / 12 threads). The solver uses one thread |
| RAM | 16 GB (15.3 GB usable) |
| OS | Windows 11 Home |
| Python / OR-Tools | 3.12.10 / 9.15.6755 |
| OSRM | v6.0.0, car profile, MLD; Geofabrik extracts dated 2026-11-16, `delhi-ncr` cut ([infra/osrm](../infra/osrm/README.md)) |
| Solver settings | `GUIDED_LOCAL_SEARCH`. Default bench: `PATH_CHEAPEST_ARC`, distance only. `--production`: see "Compact routes" |

## Dataset

Generated by [`bench/dataset.py`](routewise_optimizer/bench/dataset.py) with seed 5. The same
seed always gives the same output, and a test checks that the committed file still matches it.

- **Depot:** Okhla Industrial Area Phase II.
- **200 stops**, spread over 17 areas: Gurugram (DLF Ph 1–3, Sohna Rd, Sector 56, Palam
  Vihar), Noida (Sectors 18, 50, 62, 137), South Delhi (Saket, Lajpat Nagar, Greater Kailash,
  Malviya Nagar, Vasant Kunj) and West Delhi (Janakpuri, Rajouri Garden, Dwarka, Punjabi
  Bagh). Each area has a radius of 0.8–1.5 km. No stop is more than 276 m from a road (a test
  allows up to 300 m).
- **Demand:** 1–15 units per stop. **Service time:** 3–10 min per stop.
- **Time windows:** 69 stops (35%) have a 2-hour slot (09–11, 12–14 or 16–18). The rest are open
  for the whole shift.
- **Fleet:** 10 vans of 200 units each, with 09:00–19:00 shifts. Total demand is 1,575 of 2,000
  (79% of capacity).

Files: `bench/data/delhi_ncr_200.json` (the dataset, in the `packages/shared` field names) and
`bench/data/delhi_ncr_200.matrix.json.gz` (the OSRM distance and duration matrices, plus how far
each point is from a road). The matrix is committed so CI can run the benchmark without OSRM.

## Nearest-neighbour baseline

[`bench/baseline.py`](routewise_optimizer/bench/baseline.py). It fills one van at a time. From
where it is, a van goes to the nearest unserved stop (by distance) that it can still serve:

- the stop's demand fits in the remaining capacity
- the van can start service before the stop's window closes (it may wait if early)
- the van can still get back to the depot before its shift ends

When no stop qualifies, the van returns to the depot and the next one starts. It respects the
same constraints as the solver, so the comparison is fair and both results can be checked by
`check_solution`.

## In CI

`tests/test_bench.py::test_acceptance_200_stops_10_vehicles` (marker `bench`) runs on every PR
with a 15 s limit. It checks that the solve takes under 30 s, saves at least 15% of km, leaves
no more stops unserved than the baseline, and that both solutions pass `check_solution`. On this
laptop the solver passes 15% within 2 s, which leaves a wide margin for slower CI runners.
`test_acceptance_compact_routes` checks the #49 target (see "Compact routes"). To skip both
locally: `pytest -m "not bench"`.

## 500 stops / 20 vans (#30)

The stretch goal: at least 15% fewer km than nearest neighbour **in under 30 s**, with no more
stops unserved. When #30 was opened (one start, distance only) the solver managed 2.7% in 20 s.

**What changed:** nothing in the search itself. The #49 settings (3 starts in parallel, van cost,
long-leg penalty) already do most of the work; at 500 stops the fixed limit of 500 solutions per
start just ended the search too early (~10 s, 13-16%). Solutions come more slowly as the search
goes on, and unevenly, so the limit now grows for large plans: `solution_limit_for(stops,
base)` keeps 500 up to 300 stops and allows 700 (7/5) above. The API also caps every plan
over 100 stops at 30 s (it was 60 s above 300 stops). When the cap ends the search, the job
says so (`hitTimeLimit`) and a rerun may differ slightly; below the cap the plan is
reproducible as before.

**Zones were not needed** for the target, so they're not built; they remain the next step if
plans grow past ~800 stops or Phase 2's mid-day re-solves need to be faster.

Run on 2026-12-06 (Ryzen 5 7640HS), production settings, `--time-limit 25`, matrix from OSRM.
The seed-5 set is committed (`delhi_ncr_500`, with its matrix) and CI runs it
(`test_acceptance_500_stops_20_vehicles`).

| Dataset | Method | Time | Total km | Vans | Unserved | Avg span | Fewer km |
|---|---|---|---|---|---|---|---|
| seed 5 (committed) | Nearest neighbour | 0.0 s | 1,409.4 | 20 | 15 | 11.3 km | |
| | Before (#49 settings, 500 solutions) | 10.9 s | 1,191.6 | 17 | 0 | 7.4 km | 15.5% |
| | **#30 (700 solutions, 25 s cap)** | 25.1 s | **1,161.8** | 17 | 0 | 7.1 km | **17.6%** |
| seed 11 | Nearest neighbour | 0.1 s | 1,627.0 | 20 | 2 | 13.3 km | |
| | Before | 10.4 s | 1,276.2 | 16 | 0 | 10.1 km | 21.6% |
| | **#30** | 25.1 s | **1,247.9** | 16 | 0 | 9.9 km | **23.3%** |
| seed 23 | Nearest neighbour | 0.1 s | 1,594.0 | 20 | 7 | 13.6 km | |
| | Before | 9.7 s | 1,385.7 | 16 | 0 | 11.5 km | 13.1% (missed) |
| | **#30** | 21.0 s | **1,306.1** | 16 | 0 | 12.1 km | **18.1%** |

The 200-stop benchmark is unchanged: it stays under 300 stops, so it keeps 500 solutions and
its #49 numbers above.
