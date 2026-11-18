"""Geocoder bake-off (#11b, feeds docs/adr/0002): run providers over a set of known places and
measure how close their pins land.

    python -m app.cli geocode-bakeoff --prepare-truth          # fill candidate ground truth
    python -m app.cli geocode-bakeoff --providers mappls,nominatim

The dataset (bakeoff/delhi_ncr_places.csv) is public places only (no personal data), with
queries written the way dispatchers type addresses. Ground truth:
- `--prepare-truth` fills empty truth columns from OpenStreetMap (Nominatim, searching the
  place's *name*), marked truth_source=osm and verified=no.
- A person then checks points on satellite imagery or another map and sets verified=yes, with
  verified_by saying how: "manual" (the point was placed by hand, independent of OSM) or
  "osm_sampled" (an OSM point spot-checked and kept). OSM points still favour Nominatim, an OSM
  geocoder, so the report shows all rows, verified rows, and hand-placed rows only.

Metrics per provider: found, within 200 m, median and 90th-percentile error, pincode match
(the provider's pincode equals the given one: the area check's main signal), accuracy of
high- vs low-confidence pins, and response time. Also, if pincode centroids are loaded: how
far each centroid source sits from the true points (GeoNames vs India Post).
"""

from __future__ import annotations

import csv
import statistics
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from app.geocode import Geocoder, GeocodeResult, LatLng
from app.geocode.assess import haversine_km
from app.geocode.http import GeocoderUnavailable

COLUMNS = [
    "id", "name", "query", "pincode", "truth_lat", "truth_lng", "truth_source", "verified",
    "verified_by",
]  # fmt: skip
VERIFIED_BY = ("manual", "osm_sampled")
NEAR_M = 200
HIGH_CONFIDENCE = 0.7


@dataclass
class Place:
    id: str
    name: str
    query: str
    pincode: str
    truth: LatLng | None
    truth_source: str
    verified: bool
    # "manual" (placed by hand) or "osm_sampled" (an OSM point spot-checked); "" otherwise.
    verified_by: str = ""


@dataclass
class Outcome:
    place: Place
    result: GeocodeResult | None
    error: str | None
    ms: float

    @property
    def error_m(self) -> float | None:
        if self.result is None or self.place.truth is None:
            return None
        return haversine_km(self.result.location, self.place.truth) * 1000


@dataclass
class Summary:
    provider: str
    rows: int
    found: int
    near: int
    errors_m: list[float] = field(default_factory=list)
    pincode_match: int = 0
    pincode_reported: int = 0
    high: tuple[int, int] = (0, 0)  # (near, total) for confidence >= 0.7
    low: tuple[int, int] = (0, 0)
    ms: list[float] = field(default_factory=list)
    failures: int = 0


def read_places(path: Path) -> list[Place]:
    with open(path, encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    out = []
    for r in rows:
        lat, lng = r.get("truth_lat"), r.get("truth_lng")
        truth = LatLng(float(lat), float(lng)) if lat and lng else None
        verified = (r.get("verified") or "").lower() == "yes"
        by = (r.get("verified_by") or "").strip().lower()
        if verified and by not in VERIFIED_BY:
            raise ValueError(
                f"row {r['id']}: verified=yes needs verified_by = manual or osm_sampled"
            )
        out.append(
            Place(r["id"], r["name"], r["query"], r["pincode"], truth,
                  r.get("truth_source") or "", verified, by if verified else "")
        )  # fmt: skip
    return out


def write_places(path: Path, places: Sequence[Place]) -> None:
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(COLUMNS)
        for p in places:
            w.writerow([
                p.id, p.name, p.query, p.pincode,
                f"{p.truth.lat:.6f}" if p.truth else "", f"{p.truth.lng:.6f}" if p.truth else "",
                p.truth_source, "yes" if p.verified else ("no" if p.truth else ""),
                p.verified_by,
            ])  # fmt: skip


async def prepare_truth(places: list[Place], osm: Geocoder) -> int:
    """Fill missing truth from OSM by searching each place's name (not the messy query)."""
    filled = 0
    for p in places:
        if p.truth is not None:
            continue
        r = await osm.geocode(p.name, p.pincode)
        if r is None:
            r = await osm.geocode(p.name, None)
        if r is not None:
            p.truth, p.truth_source, p.verified = r.location, "osm", False
            filled += 1
    return filled


async def run(places: list[Place], geocoder: Geocoder) -> list[Outcome]:
    out = []
    for p in places:
        t0 = time.perf_counter()
        try:
            result, error = await geocoder.geocode(p.query, p.pincode), None
        except GeocoderUnavailable as exc:
            result, error = None, str(exc)
        out.append(Outcome(p, result, error, (time.perf_counter() - t0) * 1000))
    return out


def summarize(provider: str, outcomes: list[Outcome]) -> Summary:
    s = Summary(provider, len(outcomes), 0, 0)
    hi = [0, 0]
    lo = [0, 0]
    for o in outcomes:
        s.ms.append(o.ms)
        if o.error:
            s.failures += 1
        if o.result is None:
            continue
        s.found += 1
        if o.result.pincode:
            s.pincode_reported += 1
            s.pincode_match += o.result.pincode == o.place.pincode
        err = o.error_m
        if err is None:
            continue
        s.errors_m.append(err)
        near = err <= NEAR_M
        s.near += near
        bucket = hi if o.result.confidence >= HIGH_CONFIDENCE else lo
        bucket[0] += near
        bucket[1] += 1
    s.high, s.low = (hi[0], hi[1]), (lo[0], lo[1])
    return s


def _truth_line(outcomes: list[Outcome]) -> str:
    places = [o.place for o in outcomes]
    manual = sum(p.verified_by == "manual" for p in places)
    sampled = sum(p.verified_by == "osm_sampled" for p in places)
    unchecked = sum(p.truth is not None and not p.verified for p in places)
    missing = sum(p.truth is None for p in places)
    return (
        f"Ground truth: {manual} placed by hand (manual), {sampled} OSM points spot-checked "
        f"(osm_sampled), {unchecked} OSM points not checked, {missing} without a point."
    )


def _pct(n: int, d: int) -> str:
    return f"{100 * n / d:.0f}% ({n}/{d})" if d else "–"


def _q(values: list[float], q: float) -> str:
    if not values:
        return "–"
    v = sorted(values)
    return f"{v[min(len(v) - 1, int(q * len(v)))]:,.0f} m"


def report(
    runs: dict[str, list[Outcome]],
    centroid_errors: dict[str, list[float]],
    *,
    dataset: str,
    terms: dict[str, str],
) -> str:
    lines = [
        f"# Geocoder bake-off: {date.today().isoformat()}",
        "",
        (
            f"Dataset: `{dataset}` ({len(next(iter(runs.values()), []))} public places in Delhi NCR,"
            " queries written as dispatchers type them). Ground truth: OpenStreetMap candidates,"
            " checked by hand where `verified=yes`. OSM points favour Nominatim (an OSM geocoder),"
            " so the hand-placed table is the fairest comparison."
        ),
        "",
        _truth_line(next(iter(runs.values()), [])),
        "",
    ]
    for title, keep in (
        ("All rows", lambda o: True),
        ("Verified rows (manual + osm_sampled)", lambda o: o.place.verified),
        ("Hand-placed rows only (verified_by=manual)", lambda o: o.place.verified_by == "manual"),
    ):
        lines += [f"## {title}", "",
                  "| | " + " | ".join(runs) + " |",
                  "|---|" + "---|" * len(runs)]  # fmt: skip
        sums = {p: summarize(p, [o for o in outs if keep(o)]) for p, outs in runs.items()}
        rows = [
            ("Places", lambda s: str(s.rows)),
            ("Found", lambda s: _pct(s.found, s.rows)),
            (f"Within {NEAR_M} m of truth", lambda s: _pct(s.near, len(s.errors_m))),
            ("Median error", lambda s: _q(s.errors_m, 0.5)),
            ("90th percentile error", lambda s: _q(s.errors_m, 0.9)),
            ("Pincode reported", lambda s: _pct(s.pincode_reported, s.found)),
            ("Pincode matches the given one", lambda s: _pct(s.pincode_match, s.pincode_reported)),
            (f"Within {NEAR_M} m, confidence ≥ {HIGH_CONFIDENCE}", lambda s: _pct(*s.high)),
            (f"Within {NEAR_M} m, confidence < {HIGH_CONFIDENCE}", lambda s: _pct(*s.low)),
            (
                "Median response time",
                lambda s: f"{statistics.median(s.ms):.0f} ms" if s.ms else "–",
            ),
            ("Errors (unavailable)", lambda s: str(s.failures)),
        ]
        for label, fn in rows:
            lines.append(f"| {label} | " + " | ".join(fn(sums[p]) for p in runs) + " |")
        lines.append("")
    if centroid_errors:
        lines += ["## Pincode centroids vs true points", "",
                  "| Source | Places | Median distance | 90th percentile | Within 2 km |",
                  "|---|---|---|---|---|"]  # fmt: skip
        for source, errs in centroid_errors.items():
            near = sum(e <= 2000 for e in errs)
            lines.append(
                f"| {source} | {len(errs)} | {_q(errs, 0.5)} | {_q(errs, 0.9)} | "
                f"{_pct(near, len(errs))} |"
            )
        lines.append("")
    lines += ["## Cost and terms", "", "| Provider | Cost / 1,000 lookups | Storage and display terms |",
              "|---|---|---|"]  # fmt: skip
    for p in runs:
        lines.append(f"| {p} | {terms.get(p, '?')} |")
    lines += ["", "## Misses", ""]
    for p, outs in runs.items():
        far = sorted(
            (o for o in outs if (o.error_m or 0) > NEAR_M), key=lambda o: -(o.error_m or 0)
        )
        none = [o for o in outs if o.result is None]
        lines.append(f"**{p}**: not found {len(none)}"
                     + (f" ({', '.join(o.place.name for o in none[:8])})" if none else ""))  # fmt: skip
        for o in far[:8]:
            lines.append(f"- {o.place.name}: {o.error_m:,.0f} m off (confidence "
                         f"{o.result.confidence if o.result else '–'})")  # fmt: skip
        lines.append("")
    return "\n".join(lines)


# Known at the time of writing; the ADR records the final figures.
TERMS = {
    "mappls": "Unpublished: quote from Mappls sales | To confirm in writing with Mappls",
    "nominatim": "Free on the public server (1 request/s, no bulk use); self-hosting costs a "
    "server | ODbL: storing and showing results is allowed with attribution",
    "google": "See Google Maps Platform pricing | No display on non-Google maps; cache "
    "coordinates 30 days at most",
    "fake": "– | –",
}
