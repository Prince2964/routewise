"""Turn a provider's answer into a pin status and, when it needs a human, a reason.

Rules (#11b):
1. Nothing found: the pincode's centroid if we know it ("pincode_fallback"), else "not_found".
2. The main area check: the provider placed the address in a different pincode than the one
   given -> "pincode_mismatch" (confidence capped at 0.3).
3. A soft hint, off by default: the pin is more than `geocode_centroid_hint_km` from the
   pincode's centroid -> "far_from_pincode". Only for trusted centroids: GeoNames centroids
   can be kilometres off and would raise false alarms.
4. Low provider confidence -> "low_confidence".
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from app.geocode import Centroid, GeocodeResult, LatLng

# Centroid sources good enough for the distance hint.
TRUSTED_CENTROIDS = frozenset({"indiapost", "test"})
MISMATCH_CAP = 0.3


@dataclass(frozen=True)
class Assessment:
    status: str  # ok | low_confidence | pincode_fallback | failed (as addresses.geocode_status)
    reason: str | None  # addresses.geocode_reason
    location: LatLng | None
    confidence: float | None
    provider: str | None


def haversine_km(a: LatLng, b: LatLng) -> float:
    r = 6371.0088
    p1, p2 = math.radians(a.lat), math.radians(b.lat)
    dp, dl = p2 - p1, math.radians(b.lng - a.lng)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


def assess(
    result: GeocodeResult | None,
    *,
    pincode: str | None,
    centroid: Centroid | None,
    min_confidence: float,
    centroid_hint_km: float | None = None,
) -> Assessment:
    if result is None:
        if centroid is not None:
            return Assessment(
                "pincode_fallback", "pincode_fallback", centroid.location, None, "pincode"
            )
        return Assessment("failed", "not_found", None, None, None)

    def flagged(reason: str, confidence: float) -> Assessment:
        return Assessment("low_confidence", reason, result.location, confidence, result.provider)

    if pincode and result.pincode and result.pincode != pincode:
        return flagged("pincode_mismatch", min(result.confidence, MISMATCH_CAP))
    if (
        centroid_hint_km is not None
        and centroid is not None
        and centroid.source in TRUSTED_CENTROIDS
        and haversine_km(result.location, centroid.location) > centroid_hint_km
    ):
        return flagged("far_from_pincode", result.confidence)
    if result.confidence < min_confidence:
        return flagged("low_confidence", result.confidence)
    return Assessment("ok", None, result.location, result.confidence, result.provider)
