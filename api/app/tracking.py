"""Live tracking (#17): store the phone's GPS pings and publish each driver's latest position.

Pings go into `gps_pings` (a TimescaleDB hypertable; see the model). The phone resends a batch
it isn't sure arrived, so (device_id, time) is the key and a repeat is ignored. A ping whose time
is more than `MAX_FUTURE_S` ahead of the server or older than `MAX_AGE_S` is ignored: a phone
with a wrong clock shouldn't put a van somewhere else in the history. The key is global, not
per org (a hardware unit's IMEI is global too): the app's device ID is a random install ID, so
another org can't guess one to collide with.

After the commit, the newest ping of a batch is published to Redis on the org's channel
(`channel()`) and kept in the org's last-position hash (`last_key()`, one field per driver) for
a console that connects later (the WebSocket). Each position says since when the van has been
within `STILL_RADIUS_M` of it (`still_since`, from the driver's pings of the last
`STILL_LOOKBACK`), for Live Ops' "long idle" alert (#87). A position never replaces a newer one: an
offline phone sending yesterday's backlog doesn't move its van back. Redis being down never
loses pings; the live map just misses them.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from redis.asyncio import Redis
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import GpsPing, Route
from app.schemas import LatLng, LivePosition, PingBatchIn, PingIn, PingsAccepted

MAX_FUTURE_S = 120
MAX_AGE_S = 48 * 3600
# The last-position hashes outlive a working day, and go once nobody has sent for this long.
LAST_POSITION_TTL_S = 2 * 24 * 3600

UTC = ZoneInfo("UTC")
# "Still" (#87): every ping since then within this distance of the newest one. Pings less
# accurate than that don't count as having moved (GPS drift indoors).
STILL_RADIUS_M = 100
STILL_LOOKBACK = timedelta(hours=2)


def channel(prefix: str, org_id: uuid.UUID) -> str:
    return f"{prefix}live:{org_id}"


def last_key(prefix: str, org_id: uuid.UUID) -> str:
    return f"{prefix}live:last:{org_id}"


def _times_key(prefix: str, org_id: uuid.UUID) -> str:
    return f"{prefix}live:t:{org_id}"


async def forget_positions(redis: Redis, prefix: str, org_id: uuid.UUID) -> None:
    """Drop the org's last known positions (the demo's nightly reset, #122: no stale vans)."""
    await redis.delete(last_key(prefix, org_id), _times_key(prefix, org_id))


def _aware(t: datetime) -> datetime:
    return t if t.tzinfo is not None else t.replace(tzinfo=UTC)


@dataclass
class Ingested:
    accepted: PingsAccepted
    latest: LivePosition | None  # to publish after the commit


async def ingest(
    s: AsyncSession, *, org_id: uuid.UUID, driver_id: uuid.UUID, body: PingBatchIn, now: datetime
) -> Ingested:
    route_id, vehicle_id = None, None
    if body.route_id is not None:
        row = (
            await s.execute(
                select(Route.id, Route.vehicle_id).where(
                    Route.org_id == org_id,
                    Route.id == body.route_id,
                    Route.driver_id == driver_id,
                    # Only once it has started: a started route is never deleted (its plan
                    # can't be unpublished or re-optimized), so the pings never block that.
                    Route.started_at.is_not(None),
                )
            )
        ).first()
        if row is not None:
            route_id, vehicle_id = row

    earliest = now - timedelta(seconds=MAX_AGE_S)
    latest_ok = now + timedelta(seconds=MAX_FUTURE_S)
    # One row per time: two fixes in a batch with the same time are one ping.
    usable: dict[datetime, PingIn] = {}
    for p in body.pings:
        t = _aware(p.time)
        if earliest <= t <= latest_ok:
            usable.setdefault(t, p)
    ignored = len(body.pings) - len(usable)

    stored = 0
    if usable:
        rows = [
            {
                "org_id": org_id,
                "device_id": body.device_id,
                "time": t,
                "driver_id": driver_id,
                "vehicle_id": vehicle_id,
                "route_id": route_id,
                "location": f"SRID=4326;POINT({p.lng} {p.lat})",  # PostGIS order: lng, lat
                "accuracy_m": p.accuracy_m,
                "speed_mps": p.speed_mps,
                "heading_deg": p.heading_deg,
                "battery_pct": p.battery_pct,
            }
            for t, p in usable.items()
        ]
        stmt = (
            insert(GpsPing)
            .values(rows)
            .on_conflict_do_nothing(index_elements=["device_id", "time"])
            .returning(GpsPing.time)
        )
        stored = len((await s.execute(stmt)).all())

    latest = None
    if usable:
        t = max(usable)
        p = usable[t]
        latest = LivePosition(
            driver_id=driver_id, route_id=route_id, vehicle_id=vehicle_id, time=t,
            location=LatLng(lat=p.lat, lng=p.lng), accuracy_m=p.accuracy_m,
            speed_mps=p.speed_mps, heading_deg=p.heading_deg, battery_pct=p.battery_pct,
            still_since=await still_since(s, org_id, driver_id, t, p.lat, p.lng),
        )  # fmt: skip
    accepted = PingsAccepted(
        received=len(body.pings), stored=stored, duplicates=len(usable) - stored, ignored=ignored
    )
    return Ingested(accepted, latest)


async def still_since(
    s: AsyncSession, org_id: uuid.UUID, driver_id: uuid.UUID, t: datetime, lat: float, lng: float
) -> datetime:
    """Since when the driver's pings (of the last `STILL_LOOKBACK`) have all been within
    `STILL_RADIUS_M` of (lat, lng), the position at `t`."""
    here = func.ST_GeogFromText(f"SRID=4326;POINT({lng} {lat})")
    window = (
        GpsPing.org_id == org_id,
        GpsPing.driver_id == driver_id,
        GpsPing.time > t - STILL_LOOKBACK,
        GpsPing.time <= t,
    )
    moved = await s.scalar(
        select(func.max(GpsPing.time)).where(
            *window,
            func.coalesce(GpsPing.accuracy_m, 0) <= STILL_RADIUS_M,
            ~func.ST_DWithin(GpsPing.location, here, STILL_RADIUS_M),
        )
    )
    since = await s.scalar(
        select(func.min(GpsPing.time)).where(*window, *([GpsPing.time > moved] if moved else []))
    )
    return since or t


# Replace the driver's last position only with a newer one, then publish it. One script, so two
# batches from the same phone can't race each other into publishing the older one last.
_PUBLISH = """
local cur = tonumber(redis.call('HGET', KEYS[1], ARGV[1]) or '-1')
if tonumber(ARGV[2]) <= cur then return 0 end
redis.call('HSET', KEYS[1], ARGV[1], ARGV[2])
redis.call('HSET', KEYS[2], ARGV[1], ARGV[3])
redis.call('EXPIRE', KEYS[1], ARGV[5])
redis.call('EXPIRE', KEYS[2], ARGV[5])
redis.call('PUBLISH', ARGV[4], ARGV[3])
return 1
"""


async def publish(redis: Redis, prefix: str, org_id: uuid.UUID, pos: LivePosition) -> bool:
    """Publish `pos` on the org's live channel if it's the driver's newest. True if it was."""
    payload = json.dumps(pos.model_dump(mode="json", by_alias=True))
    ms = int(pos.time.timestamp() * 1000)
    done = await redis.eval(
        _PUBLISH, 2, _times_key(prefix, org_id), last_key(prefix, org_id),
        str(pos.driver_id), str(ms), payload, channel(prefix, org_id), str(LAST_POSITION_TTL_S),
    )  # fmt: skip
    return bool(done)


async def last_positions(redis: Redis, prefix: str, org_id: uuid.UUID) -> list[LivePosition]:
    """Every driver's last published position in the org (for a console that just connected)."""
    raw = await redis.hvals(last_key(prefix, org_id))
    return [LivePosition.model_validate_json(v) for v in raw]
