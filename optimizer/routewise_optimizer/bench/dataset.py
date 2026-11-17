"""Seeded synthetic Delhi NCR delivery dataset for the benchmark.

`generate()` is pure and deterministic: the same arguments always give the same dataset. Stops
are sampled around real residential and commercial areas in Gurugram, Noida, South Delhi and
West Delhi, each with a small radius so points land on built-up streets (not in the Ridge
forest or the Yamuna).

The JSON layout follows `Stop` / `Vehicle` in packages/shared (camelCase, `{lat, lng}`, clock
times in seconds since midnight), plus a `shift` per vehicle and the depot.
"""

from __future__ import annotations

import json
import math
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from routewise_optimizer.vrptw import SolveOptions, Stop, Vehicle, VrpProblem

DATA_DIR = Path(__file__).parent / "data"
DEFAULT_NAME = "delhi_ncr_200"
DEFAULT_SEED = 5  # issue #5
DEFAULT_STOPS = 200
DEFAULT_VEHICLES = 10

M_PER_DEG_LAT = 111_320.0

# Okhla Industrial Area Phase II: central to South Delhi, Noida and Gurugram.
DEPOT = {
    "id": "DEPOT-OKHLA",
    "label": "Okhla Industrial Area Ph II",
    "lat": 28.5308,
    "lng": 77.2737,
}


@dataclass(frozen=True)
class Area:
    name: str
    lat: float
    lng: float
    radius_m: float
    weight: float  # relative share of stops


AREAS: tuple[Area, ...] = (
    # Gurugram
    Area("DLF Phase 1-3, Gurugram", 28.4840, 77.0960, 1500, 3),
    Area("Sohna Road, Gurugram", 28.4120, 77.0420, 1200, 2),
    Area("Sector 56, Gurugram", 28.4230, 77.1000, 1000, 1.5),
    Area("Palam Vihar, Gurugram", 28.5080, 77.0390, 1000, 1.5),
    # Noida
    Area("Sector 18, Noida", 28.5700, 77.3220, 1000, 2),
    Area("Sector 62, Noida", 28.6270, 77.3650, 1200, 2),
    Area("Sector 50, Noida", 28.5700, 77.3640, 1000, 1.5),
    Area("Sector 137, Noida", 28.5100, 77.4040, 1000, 1),
    # South Delhi
    Area("Saket", 28.5245, 77.2066, 1000, 2),
    Area("Lajpat Nagar", 28.5677, 77.2433, 1000, 2),
    Area("Greater Kailash", 28.5490, 77.2340, 1000, 2),
    Area("Malviya Nagar", 28.5355, 77.2090, 800, 1.5),
    Area("Vasant Kunj", 28.5200, 77.1580, 1200, 1.5),
    # West Delhi
    Area("Janakpuri", 28.6219, 77.0878, 1200, 2),
    Area("Rajouri Garden", 28.6492, 77.1226, 1000, 2),
    Area("Dwarka", 28.5921, 77.0460, 1500, 2.5),
    Area("Punjabi Bagh", 28.6690, 77.1310, 1000, 1.5),
)

H = 3600
SHIFT = (9 * H, 19 * H)  # 09:00-19:00
SLOTS = ((9 * H, 11 * H), (12 * H, 14 * H), (16 * H, 18 * H))  # 2-hour delivery slots
SLOT_SHARE = 0.4  # share of stops with a narrow slot; the rest are open all shift
DEMAND = (1, 15)  # units per stop, inclusive
SERVICE_MIN = (3, 10)  # minutes per stop, inclusive
FLEET_UTILISATION = 0.8  # total demand / total fleet capacity


def _point_near(rng: random.Random, area: Area) -> tuple[float, float]:
    """Uniform point in a disc of `area.radius_m` around the area centre, rounded to ~0.1 m."""
    r = area.radius_m * math.sqrt(rng.random())
    theta = 2 * math.pi * rng.random()
    dlat = r * math.sin(theta) / M_PER_DEG_LAT
    dlng = r * math.cos(theta) / (M_PER_DEG_LAT * math.cos(math.radians(area.lat)))
    return round(area.lat + dlat, 6), round(area.lng + dlng, 6)


def generate(
    seed: int = DEFAULT_SEED,
    n_stops: int = DEFAULT_STOPS,
    n_vehicles: int = DEFAULT_VEHICLES,
    name: str | None = None,
) -> dict[str, Any]:
    """Build the dataset as a JSON-ready dict. Same arguments, same output."""
    if n_stops < 1 or n_vehicles < 1:
        raise ValueError("need at least one stop and one vehicle")
    rng = random.Random(seed)
    weights = [a.weight for a in AREAS]

    stops = []
    for k in range(n_stops):
        area = rng.choices(AREAS, weights)[0]
        lat, lng = _point_near(rng, area)
        stop: dict[str, Any] = {
            "id": f"S{k + 1:03d}",
            "label": area.name,
            "location": {"lat": lat, "lng": lng},
            "demand": rng.randint(*DEMAND),
            "serviceTimeSeconds": rng.randint(*SERVICE_MIN) * 60,
        }
        if rng.random() < SLOT_SHARE:
            stop["timeWindow"] = list(rng.choice(SLOTS))
        stops.append(stop)

    total = sum(s["demand"] for s in stops)
    # Round up to a multiple of 10 so capacities look like real vehicle ratings.
    capacity = 10 * math.ceil(total / (FLEET_UTILISATION * n_vehicles) / 10)
    depot_loc = {"lat": DEPOT["lat"], "lng": DEPOT["lng"]}
    vehicles = [
        {
            "id": f"VAN-{k + 1:02d}",
            "name": f"Van {k + 1}",
            "capacity": capacity,
            "depot": depot_loc,
            "shift": list(SHIFT),
        }
        for k in range(n_vehicles)
    ]
    return {
        "name": name or f"delhi_ncr_{n_stops}",
        "seed": seed,
        "depot": {"id": DEPOT["id"], "label": DEPOT["label"], "location": depot_loc},
        "stops": stops,
        "vehicles": vehicles,
    }


def points(dataset: dict[str, Any]) -> list[tuple[float, float]]:
    """Matrix points as (lat, lng): node 0 is the depot, node k is stop k-1."""
    locs = [dataset["depot"]["location"]] + [s["location"] for s in dataset["stops"]]
    return [(p["lat"], p["lng"]) for p in locs]


def to_problem(
    dataset: dict[str, Any],
    distance_m: list[list[int]],
    duration_s: list[list[int]],
    options: SolveOptions | None = None,
) -> VrpProblem:
    """VrpProblem over matrices built from `points(dataset)` (depot = node 0)."""
    stops = [
        Stop(
            node=k + 1,
            demand=s["demand"],
            service_s=s.get("serviceTimeSeconds", 0),
            time_window=tuple(s["timeWindow"]) if "timeWindow" in s else None,
            id=s["id"],
        )
        for k, s in enumerate(dataset["stops"])
    ]
    vehicles = [
        Vehicle(capacity=v["capacity"], start_node=0, shift=tuple(v["shift"]), id=v["id"])
        for v in dataset["vehicles"]
    ]
    return VrpProblem(distance_m, duration_s, stops, vehicles, options or SolveOptions())


# --------------------------------------------------------------------------- files


def dumps(dataset: dict[str, Any]) -> str:
    """JSON with one stop / vehicle per line, so diffs stay readable."""

    def line(x: Any) -> str:
        return json.dumps(x, separators=(", ", ": "))

    head = {k: v for k, v in dataset.items() if k not in ("stops", "vehicles")}
    parts = [line(head)[:-1]]  # drop the closing brace
    for key in ("stops", "vehicles"):
        items = ",\n".join(f"    {line(x)}" for x in dataset[key])
        parts.append(f', "{key}": [\n{items}\n  ]')
    return "".join(parts) + "}\n"


def dataset_path(name: str = DEFAULT_NAME) -> Path:
    return DATA_DIR / f"{name}.json"


def load(name: str = DEFAULT_NAME) -> dict[str, Any]:
    return json.loads(dataset_path(name).read_text(encoding="utf-8"))


def save(dataset: dict[str, Any], path: Path | None = None) -> Path:
    path = path or dataset_path(dataset["name"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dumps(dataset), encoding="utf-8", newline="\n")
    return path
