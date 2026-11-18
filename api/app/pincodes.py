"""Pincode centroids: reference data for the pincode fallback pin and (in #11b) the area check.

Two steps, so the source can change without touching the loader:

1. aggregate (source-specific): a raw directory -> one row per pincode, in our canonical CSV
   `pincode,district,state,lat,lng,places` (the median of the places' coordinates).
       python -m app.cli aggregate-pincodes --source geonames IN.txt -o data/pincodes.csv.gz
   Sources: "geonames" (GeoNames postal codes, IN.txt, CC BY 4.0) and "indiapost" (the All
   India Pincode Directory CSV from data.gov.in, Government Open Data Licence - India).
2. load (any source): the canonical CSV into the `pincodes` table (upsert, idempotent).
       python -m app.cli load-pincodes [data/pincodes.csv.gz]

The committed data/pincodes.csv.gz comes from GeoNames (attribution in the README).
"""

from __future__ import annotations

import csv
import gzip
import io
import statistics
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

# Relative to the working directory: api/ in development, /srv in the Docker image.
DEFAULT_PATH = Path("data") / "pincodes.csv.gz"
CANONICAL_HEADER = ["pincode", "district", "state", "lat", "lng", "places"]
# India's bounding box (with the islands): coordinates outside it are data errors.
LAT_RANGE, LNG_RANGE = (6.0, 37.5), (68.0, 98.0)


@dataclass(frozen=True)
class Place:
    pincode: str
    district: str | None
    state: str | None
    lat: float
    lng: float


@dataclass(frozen=True)
class Centroid:
    pincode: str
    district: str | None
    state: str | None
    lat: float
    lng: float
    places: int


def _float(s: str) -> float | None:
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


def _valid(pincode: str, lat: float | None, lng: float | None) -> bool:
    return (
        len(pincode) == 6 and pincode.isdigit() and pincode[0] != "0"
        and lat is not None and lng is not None
        and LAT_RANGE[0] <= lat <= LAT_RANGE[1] and LNG_RANGE[0] <= lng <= LNG_RANGE[1]
    )  # fmt: skip


def _clean(s: str | None) -> str | None:
    s = " ".join((s or "").split())
    return s.title() if s and s.isupper() else (s or None)


def read_geonames(lines: Iterable[str]) -> Iterator[Place]:
    """GeoNames postal codes (tab-separated): country, postal code, place, admin1 (state),
    admin1 code, admin2 (district), admin2 code, admin3, admin3 code, lat, lng, accuracy."""
    for line in lines:
        f = line.rstrip("\n").split("\t")
        if len(f) < 11 or f[0] != "IN":
            continue
        pin, lat, lng = f[1].strip(), _float(f[9]), _float(f[10])
        if _valid(pin, lat, lng):
            yield Place(pin, _clean(f[5]), _clean(f[3]), lat, lng)  # type: ignore[arg-type]


def read_indiapost(lines: Iterable[str]) -> Iterator[Place]:
    """data.gov.in "All India Pincode Directory" CSV: pincode, district, statename, latitude,
    longitude (other columns ignored; "NA" coordinates skipped)."""
    reader = csv.DictReader(lines)
    for r in reader:
        row = {k.strip().lower(): (v or "").strip() for k, v in r.items() if k}
        pin, lat, lng = (
            row.get("pincode", ""),
            _float(row.get("latitude")),
            _float(row.get("longitude")),
        )
        if _valid(pin, lat, lng):
            yield Place(pin, _clean(row.get("district")), _clean(row.get("statename")), lat, lng)  # type: ignore[arg-type]


READERS = {"geonames": read_geonames, "indiapost": read_indiapost}


def aggregate(places: Iterable[Place]) -> list[Centroid]:
    """One centroid per pincode: the median latitude and longitude of its places (robust to a
    stray wrong coordinate), and the most common district and state."""
    by_pin: dict[str, list[Place]] = defaultdict(list)
    for p in places:
        by_pin[p.pincode].append(p)
    out = []
    for pin in sorted(by_pin):
        ps = by_pin[pin]
        district = Counter(p.district for p in ps if p.district).most_common(1)
        state = Counter(p.state for p in ps if p.state).most_common(1)
        out.append(
            Centroid(
                pin,
                district[0][0] if district else None,
                state[0][0] if state else None,
                round(statistics.median(p.lat for p in ps), 5),
                round(statistics.median(p.lng for p in ps), 5),
                len(ps),
            )
        )
    return out


def aggregate_file(source: str, raw: Path, output: Path) -> int:
    """Raw directory file -> canonical CSV.gz. Returns the number of pincodes."""
    with open(raw, encoding="utf-8", errors="replace", newline="") as fh:
        centroids = aggregate(READERS[source](fh))
    write_canonical(centroids, output)
    return len(centroids)


def write_canonical(centroids: list[Centroid], path: Path) -> None:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(CANONICAL_HEADER)
    for c in centroids:
        w.writerow([c.pincode, c.district or "", c.state or "", c.lat, c.lng, c.places])
    # No name and mtime=0 in the gzip header: the same data always gives the same bytes.
    with open(path, "wb") as fh, gzip.GzipFile(filename="", fileobj=fh, mode="wb", mtime=0) as gz:
        gz.write(buf.getvalue().encode())


def read_canonical(path: Path) -> list[Centroid]:
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8", newline="") as fh:  # type: ignore[operator]
        reader = csv.DictReader(fh)
        if reader.fieldnames != CANONICAL_HEADER:
            raise ValueError(f"expected columns {CANONICAL_HEADER}, got {reader.fieldnames}")
        return [
            Centroid(r["pincode"], r["district"] or None, r["state"] or None,
                     float(r["lat"]), float(r["lng"]), int(r["places"]))
            for r in reader
            if _valid(r["pincode"], _float(r["lat"]), _float(r["lng"]))
        ]  # fmt: skip


async def load(session: AsyncSession, centroids: list[Centroid], source: str = "geonames") -> int:
    """Upsert into `pincodes` (owner connection: the app role can only read the table).
    `source` says where the centroids came from ("geonames", "indiapost"): the distance hint in
    the area check only trusts some sources."""
    sql = text(
        "INSERT INTO pincodes (pincode, district, state, location, offices, source) "
        "VALUES (:pincode, :district, :state, "
        "ST_SetSRID(ST_MakePoint(:lng, :lat), 4326)::geography, :places, :source) "
        "ON CONFLICT (pincode) DO UPDATE SET district = EXCLUDED.district, "
        "state = EXCLUDED.state, location = EXCLUDED.location, offices = EXCLUDED.offices, "
        "source = EXCLUDED.source"
    )
    rows = [{**c.__dict__, "source": source} for c in centroids]
    for i in range(0, len(rows), 2000):
        await session.execute(sql, rows[i : i + 2000])
    return len(rows)
