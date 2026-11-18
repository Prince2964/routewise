"""Geocoding behind one interface, so the provider can change without touching callers.

    result = await geocoder.geocode(address, pincode)   # GeocodeResult | None

Providers in #11a: `FakeGeocoder` (tests, CI). Google and an Indian provider come in #11b, with
the shared cache wrapping whichever is configured. When a provider finds nothing, the importer
falls back to the pincode's centroid (`pincode_centroid`), clearly marked as approximate.
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


@dataclass(frozen=True)
class LatLng:
    lat: float
    lng: float


@dataclass(frozen=True)
class GeocodeResult:
    location: LatLng
    # 0..1: how sure the provider is that this is the address (see #11b for the scoring).
    confidence: float
    provider: str
    # The pincode the provider placed it in, when it says (for the area check in #11b).
    pincode: str | None = None


class Geocoder(Protocol):
    name: str

    async def geocode(self, address: str, pincode: str | None) -> GeocodeResult | None: ...


CentroidLookup = Callable[[str], Awaitable[LatLng | None]]


async def pincode_centroid(session: AsyncSession, pincode: str | None) -> LatLng | None:
    if not pincode:
        return None
    row = (
        await session.execute(
            text(
                "SELECT ST_Y(location::geometry) AS lat, ST_X(location::geometry) AS lng "
                "FROM pincodes WHERE pincode = :p"
            ),
            {"p": pincode},
        )
    ).first()
    return LatLng(row.lat, row.lng) if row else None


class FakeGeocoder:
    """Deterministic pins for tests: a point within ~300 m of the pincode centroid, derived
    from a hash of the address. Markers in the address control the outcome:
    "[low]" -> confidence 0.4, "[fail]" -> not found. Counts its calls."""

    name = "fake"

    def __init__(self, centroid: CentroidLookup) -> None:
        self._centroid = centroid
        self.calls = 0

    async def geocode(self, address: str, pincode: str | None) -> GeocodeResult | None:
        self.calls += 1
        if "[fail]" in address.lower():
            return None
        base = (await self._centroid(pincode)) if pincode else None
        base = base or LatLng(28.6139, 77.2090)  # Connaught Place when there's no pincode
        h = hashlib.sha256(address.encode()).digest()
        dlat = (h[0] / 255 - 0.5) * 0.005  # about +-280 m
        dlng = (h[1] / 255 - 0.5) * 0.005 / math.cos(math.radians(base.lat))
        confidence = 0.4 if "[low]" in address.lower() else 0.9
        return GeocodeResult(
            LatLng(round(base.lat + dlat, 6), round(base.lng + dlng, 6)),
            confidence,
            self.name,
            pincode,
        )
