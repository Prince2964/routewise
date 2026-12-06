"""Benchmark: dataset generator, saved OSRM matrix, CLI and the Phase 0 acceptance targets."""

import gzip
import json

import pytest

from routewise_optimizer import SolveOptions, check_solution, solve
from routewise_optimizer.baseline import nearest_neighbour
from routewise_optimizer.bench import dataset as ds
from routewise_optimizer.bench import matrix as mx
from routewise_optimizer.bench.__main__ import PRODUCTION, main, run
from routewise_optimizer.vrptw import solution_limit_for

# Delhi NCR bounding box used for the OSRM cut (infra/osrm): west, south, east, north.
NCR = (76.75, 28.15, 77.65, 28.95)
MAX_SNAP_M = 300  # further than this from a road usually means a bad point


@pytest.fixture(scope="module")
def dataset() -> dict:
    return ds.load()


@pytest.fixture(scope="module")
def saved_matrix(dataset):
    return mx.load(dataset)


# ------------------------------------------------------------------ generator


def test_generator_is_deterministic() -> None:
    assert ds.generate(seed=1) == ds.generate(seed=1)
    assert ds.generate(seed=1) != ds.generate(seed=2)


def test_committed_dataset_matches_the_generator(dataset) -> None:
    """If this fails, the generator changed: rerun `python -m routewise_optimizer.bench
    --write-data` (needs OSRM) and commit both files."""
    assert dataset == ds.generate()
    assert ds.dataset_path().read_text(encoding="utf-8") == ds.dumps(ds.generate())


def test_dataset_shape(dataset) -> None:
    assert dataset["name"] == "delhi_ncr_200"
    assert len(dataset["stops"]) == 200
    assert len(dataset["vehicles"]) == 10
    assert len({s["id"] for s in dataset["stops"]}) == 200


def test_stops_are_inside_ncr_and_cover_every_area(dataset) -> None:
    west, south, east, north = NCR
    for s in dataset["stops"]:
        loc = s["location"]
        assert south <= loc["lat"] <= north and west <= loc["lng"] <= east, s
    assert {s["label"] for s in dataset["stops"]} == {a.name for a in ds.AREAS}


def test_demand_service_and_windows_are_realistic(dataset) -> None:
    shift = tuple(dataset["vehicles"][0]["shift"])
    windowed = 0
    for s in dataset["stops"]:
        assert ds.DEMAND[0] <= s["demand"] <= ds.DEMAND[1]
        assert 3 * 60 <= s["serviceTimeSeconds"] <= 10 * 60
        if "timeWindow" in s:
            windowed += 1
            a, b = s["timeWindow"]
            assert shift[0] <= a < b <= shift[1]
            assert b - a == 2 * 3600
    # Roughly 40% narrow windows, the rest open all shift.
    assert 0.25 <= windowed / 200 <= 0.55


def test_fleet_capacity_binds_but_fits(dataset) -> None:
    demand = sum(s["demand"] for s in dataset["stops"])
    capacity = sum(v["capacity"] for v in dataset["vehicles"])
    assert 0.7 <= demand / capacity <= 0.85
    assert all(v["capacity"] >= ds.DEMAND[1] for v in dataset["vehicles"])


def test_generator_scales_for_the_stretch_goal() -> None:
    big = ds.generate(n_stops=500, n_vehicles=20)
    assert big["name"] == "delhi_ncr_500"
    assert len(big["stops"]) == 500 and len(big["vehicles"]) == 20
    with pytest.raises(ValueError):
        ds.generate(n_stops=0)


def test_dumps_is_valid_json_with_one_stop_per_line(dataset) -> None:
    text = ds.dumps(dataset)
    assert json.loads(text) == dataset
    assert text.count("\n") == len(dataset["stops"]) + len(dataset["vehicles"]) + 3


def test_save_round_trips(tmp_path) -> None:
    small = ds.generate(n_stops=3, n_vehicles=1)
    path = ds.save(small, tmp_path / "small.json")
    assert json.loads(path.read_text(encoding="utf-8")) == small


def test_to_problem_puts_the_depot_at_node_0(dataset, saved_matrix) -> None:
    p = ds.to_problem(dataset, saved_matrix.distance_m, saved_matrix.duration_s)
    assert [s.node for s in p.stops] == list(range(1, 201))
    assert all(v.start_node == 0 and v.end == 0 for v in p.vehicles)
    windowed = [s for s in dataset["stops"] if "timeWindow" in s]
    assert sum(s.time_window is not None for s in p.stops) == len(windowed)


# ------------------------------------------------------------------ saved matrix


def test_saved_matrix_is_from_osrm_and_matches_the_dataset(dataset, saved_matrix) -> None:
    assert saved_matrix.source == "osrm"
    n = len(dataset["stops"]) + 1
    assert len(saved_matrix.distance_m) == n
    assert all(len(row) == n for row in saved_matrix.duration_s)


def test_every_point_is_near_a_road(saved_matrix) -> None:
    assert max(saved_matrix.snap_distance_m) <= MAX_SNAP_M


def test_matrix_load_rejects_another_dataset(dataset) -> None:
    other = dict(dataset, stops=dataset["stops"][:-1])
    with pytest.raises(ValueError, match="doesn't match"):
        mx.load(other)


def test_matrix_save_is_byte_stable(tmp_path, dataset, saved_matrix) -> None:
    a = mx.save(dataset, saved_matrix, tmp_path / "a.gz").read_bytes()
    b = mx.save(dataset, saved_matrix, tmp_path / "b.gz").read_bytes()
    assert a == b
    # Compressed bytes can differ between zlib builds, so compare the content with the file.
    assert gzip.decompress(a) == gzip.decompress(mx.matrix_path().read_bytes())


@pytest.mark.osrm
def test_live_osrm_matrix_is_close_to_the_saved_one(osrm_url, dataset, saved_matrix) -> None:
    live = mx.build(dataset, osrm_url)
    assert live.source == "osrm"
    # Small differences are fine (a newer map extract); large ones mean the data drifted.
    d_live = sum(map(sum, live.distance_m))
    d_saved = sum(map(sum, saved_matrix.distance_m))
    assert abs(d_live - d_saved) / d_saved < 0.05


# ------------------------------------------------------------------ baseline on the dataset


def test_baseline_is_valid_on_the_dataset(dataset, saved_matrix) -> None:
    p = ds.to_problem(dataset, saved_matrix.distance_m, saved_matrix.duration_s)
    sol = nearest_neighbour(p)
    assert sol.status == "ok"
    assert check_solution(p, sol) == []
    assert len(sol.dropped) < 10


# ------------------------------------------------------------------ CLI


def test_cli_prints_both_methods(capsys) -> None:
    assert main(["--time-limit", "1"]) == 0
    out = capsys.readouterr().out
    for text in ("nearest neighbour", "OR-Tools CVRPTW", "total km", "vehicles", "unserved"):
        assert text in out
    assert "fewer km than nearest neighbour" in out


def test_cli_json(capsys) -> None:
    assert main(["--time-limit", "1", "--json"]) == 0
    r = json.loads(capsys.readouterr().out)
    assert r["matrix"] == "osrm"
    for key in ("solve_time_s", "total_km", "vehicles_used", "unserved", "violations"):
        assert key in r["solver"] and key in r["baseline"]
    assert r["baseline"]["violations"] == r["solver"]["violations"] == []


def test_cli_generated_dataset_with_haversine(capsys) -> None:
    code = main(
        ["--stops", "20", "--vehicles", "3", "--matrix", "haversine", "--time-limit", "1", "--json"]
    )
    assert code == 0
    r = json.loads(capsys.readouterr().out)
    assert (r["dataset"], r["stops"], r["vehicles"], r["matrix"]) == (
        "delhi_ncr_20",
        20,
        3,
        "haversine",
    )


def test_cli_rejects_saved_matrix_for_generated_dataset(capsys) -> None:
    assert main(["--stops", "20", "--matrix", "saved"]) == 2


def test_cli_passes_solver_options(capsys) -> None:
    args = ["--stops", "10", "--vehicles", "2", "--matrix", "haversine", "--time-limit", "0.5"]
    args += ["--first-solution", "PARALLEL_CHEAPEST_INSERTION", "--json"]
    assert main(args) == 0
    r = json.loads(capsys.readouterr().out)
    assert r["options"]["first_solution"] == "PARALLEL_CHEAPEST_INSERTION"


def test_cli_production_uses_the_api_defaults(capsys) -> None:
    args = ["--stops", "10", "--vehicles", "2", "--matrix", "haversine", "--time-limit", "5"]
    assert main([*args, "--production", "--json"]) == 0
    r = json.loads(capsys.readouterr().out)
    assert {k: r["options"][k] for k in PRODUCTION} == PRODUCTION
    assert r["solver"]["start"] and r["solver"]["hit_time_limit"] is False
    assert set(r["solver"]["compactness"]) == {
        "avg_span_km", "max_span_km", "longest_leg_km", "legs_over_5km", "mixing_pct",
    }  # fmt: skip


# ------------------------------------------------------------------ Phase 0 acceptance

ACCEPTANCE_TIME_LIMIT_S = 15.0  # below the 30 s target, leaving room for slow CI runners
MIN_SAVING = 0.15


@pytest.mark.bench
def test_acceptance_200_stops_10_vehicles(dataset, saved_matrix) -> None:
    """Phase 0 exit criterion: under 30 s, at least 15% fewer km than nearest neighbour."""
    r = run(dataset, saved_matrix, SolveOptions(time_limit_s=ACCEPTANCE_TIME_LIMIT_S))
    solver, baseline = r["solver"], r["baseline"]
    assert solver["status"] == "ok"
    assert solver["violations"] == [] and baseline["violations"] == []
    assert solver["solve_time_s"] < 30
    assert r["serves_at_least_as_many"], (solver["unserved"], baseline["unserved"])
    saving = 1 - solver["total_distance_m"] / baseline["total_distance_m"]
    assert saving >= MIN_SAVING, f"saving {saving:.1%}"


def test_solver_beats_baseline_even_with_a_short_limit(dataset, saved_matrix) -> None:
    """Quick version of the acceptance test that runs even with -m 'not bench'."""
    p = ds.to_problem(
        dataset, saved_matrix.distance_m, saved_matrix.duration_s, SolveOptions(time_limit_s=2)
    )
    sol, nn = solve(p), nearest_neighbour(p)
    assert check_solution(p, sol) == []
    assert sol.total_distance_m < nn.total_distance_m


# ------------------------------------------------------------------ #49 compactness acceptance

# Today's solver before #49 (distance only, one start, 20 s) on the committed set, from
# BENCHMARK.md: the reference for the compactness target.
TODAY_KM = 629.7
TODAY_AVG_SPAN_KM = 13.3
TODAY_VANS = 9
TODAY_UNSERVED = 0


@pytest.mark.bench
def test_acceptance_compact_routes(dataset, saved_matrix) -> None:
    """#49: with the API's defaults (van cost + long-leg penalty, 3 starts, solution limit),
    the average route span is at least 20% lower than today at no more than +3% km, with no
    more vans and no more stops unserved, and no leg between stops is a cross-city jump."""
    options = SolveOptions(
        time_limit_s=120,  # a cap only: the solution limit ends the search (~10 s here)
        solution_limit=PRODUCTION["solution_limit"],
        long_leg_threshold_m=PRODUCTION["long_leg_threshold_m"],
        long_leg_penalty_pct=PRODUCTION["long_leg_penalty_pct"],
    )
    r = run(
        dataset,
        saved_matrix,
        options,
        van_cost_m=int(PRODUCTION["van_cost_km"] * 1000),
        starts=PRODUCTION["starts"],
    )
    solver, c = r["solver"], r["solver"]["compactness"]
    assert solver["status"] == "ok" and solver["violations"] == []
    assert not solver["hit_time_limit"], "the time cap ended the search: not reproducible"
    assert solver["total_km"] <= TODAY_KM * 1.03, solver["total_km"]
    assert c["avg_span_km"] <= TODAY_AVG_SPAN_KM * 0.8, c
    assert solver["vehicles_used"] <= TODAY_VANS
    assert solver["unserved"] <= TODAY_UNSERVED
    assert c["longest_leg_km"] <= 13, c  # was 19.1 km (and R3's cross-city zigzag in the demo)


# ------------------------------------------------------------------ #30 500 stops

LARGE_TIME_LIMIT_S = 25.0  # a cap below the 30 s target; the solution limit usually ends it


@pytest.mark.bench
def test_acceptance_500_stops_20_vehicles() -> None:
    """#30: with the API's settings (solution limit scaled for size), 500 stops / 20 vans reach
    at least 15% fewer km than nearest neighbour in under 30 s, leaving no more stops
    unserved, and every route passes check_solution."""
    large = ds.load("delhi_ncr_500")
    assert (len(large["stops"]), len(large["vehicles"])) == (500, 20)
    options = SolveOptions(
        time_limit_s=LARGE_TIME_LIMIT_S,
        solution_limit=solution_limit_for(500, PRODUCTION["solution_limit"]),
        long_leg_threshold_m=PRODUCTION["long_leg_threshold_m"],
        long_leg_penalty_pct=PRODUCTION["long_leg_penalty_pct"],
    )
    r = run(large, mx.load(large), options, van_cost_m=int(PRODUCTION["van_cost_km"] * 1000),
            starts=PRODUCTION["starts"])  # fmt: skip
    solver, baseline = r["solver"], r["baseline"]
    assert solver["status"] == "ok"
    assert solver["violations"] == [] and baseline["violations"] == []
    assert solver["solve_time_s"] < 30
    assert r["serves_at_least_as_many"], (solver["unserved"], baseline["unserved"])
    assert r["saving_pct"] >= 15, r["saving_pct"]


def test_solution_limit_grows_only_for_large_plans() -> None:
    assert solution_limit_for(200, 500) == 500
    assert solution_limit_for(300, 500) == 500
    assert solution_limit_for(301, 500) == 700
    assert solution_limit_for(500, 0) == 0  # no limit stays none
