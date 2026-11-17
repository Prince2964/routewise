"""The benchmark's saved distance/duration matrix (gzipped JSON next to the dataset).

CI has no OSRM, so the OSRM matrix for the committed dataset is built once and committed. Both
the solver and the baseline read the same matrix. `build()` rebuilds it live.
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path
from typing import Any

from routewise_optimizer.bench.dataset import DATA_DIR, DEFAULT_NAME, points
from routewise_optimizer.matrix_builder import Matrix, build_matrix

DEFAULT_OSRM_URL = "http://localhost:5000"


def matrix_path(name: str = DEFAULT_NAME) -> Path:
    return DATA_DIR / f"{name}.matrix.json.gz"


def build(dataset: dict[str, Any], osrm_url: str | None = DEFAULT_OSRM_URL) -> Matrix:
    """OSRM matrix for the dataset (haversine if `osrm_url` is None or OSRM is down)."""
    return build_matrix(points(dataset), osrm_url)


def save(dataset: dict[str, Any], m: Matrix, path: Path | None = None) -> Path:
    path = path or matrix_path(dataset["name"])
    body = {
        "dataset": dataset["name"],
        "source": m.source,
        "points": [list(p) for p in points(dataset)],
        "snap_distance_m": (
            None if m.snap_distance_m is None else [round(x, 1) for x in m.snap_distance_m]
        ),
        "distance_m": m.distance_m,
        "duration_s": m.duration_s,
    }
    raw = json.dumps(body, separators=(",", ":")).encode()
    # mtime=0 keeps the file byte-identical for identical content.
    path.write_bytes(gzip.compress(raw, compresslevel=9, mtime=0))
    return path


def load_raw(name: str = DEFAULT_NAME) -> dict[str, Any]:
    return json.loads(gzip.decompress(matrix_path(name).read_bytes()))


def load(dataset: dict[str, Any]) -> Matrix:
    """The saved matrix for `dataset`. Raises if it was built for different points."""
    body = load_raw(dataset["name"])
    if [tuple(p) for p in body["points"]] != points(dataset):
        raise ValueError(
            f"saved matrix for {dataset['name']!r} doesn't match the dataset's points; "
            "rebuild it with `python -m routewise_optimizer.bench --write-data`"
        )
    return Matrix(body["distance_m"], body["duration_s"], body["source"], body["snap_distance_m"])
