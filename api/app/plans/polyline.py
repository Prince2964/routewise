"""Encoded polylines (Google's algorithm, precision 6, as OSRM uses): a route's path as a short
string instead of thousands of JSON numbers. The web decodes it (apps/web/lib/polyline.ts)."""

from __future__ import annotations

from collections.abc import Iterable

PRECISION = 6


def _chunk(value: int) -> str:
    value = ~(value << 1) if value < 0 else value << 1
    out = []
    while value >= 0x20:
        out.append(chr((0x20 | (value & 0x1F)) + 63))
        value >>= 5
    out.append(chr(value + 63))
    return "".join(out)


def encode(points: Iterable[tuple[float, float]], precision: int = PRECISION) -> str:
    """[(lat, lng), ...] -> encoded string."""
    factor = 10**precision
    out, last_lat, last_lng = [], 0, 0
    for lat, lng in points:
        ilat, ilng = round(lat * factor), round(lng * factor)
        out.append(_chunk(ilat - last_lat) + _chunk(ilng - last_lng))
        last_lat, last_lng = ilat, ilng
    return "".join(out)


def decode(text: str, precision: int = PRECISION) -> list[tuple[float, float]]:
    factor = 10**precision
    points, i, lat, lng = [], 0, 0, 0
    while i < len(text):
        deltas = []
        for _ in range(2):
            shift = result = 0
            while True:
                b = ord(text[i]) - 63
                i += 1
                result |= (b & 0x1F) << shift
                shift += 5
                if b < 0x20:
                    break
            deltas.append(~(result >> 1) if result & 1 else result >> 1)
        lat += deltas[0]
        lng += deltas[1]
        points.append((lat / factor, lng / factor))
    return points
