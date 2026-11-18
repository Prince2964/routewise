"""The shared provider cache (geocode_cache): one org's paid lookup saves every other org the
same call. It stores only the address key (sha256 of the normalized address and pincode) and
the provider's answer, never address text or customer data. The app role can only read and
insert; expired rows are ignored here and purged by the owner role
(`python -m app.cli purge-geocode-cache`). Not exposed through any API endpoint.

Negative answers ("not found") are cached too, so a bad address isn't paid for again.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import GeocodeCache
from app.geocode import GeocodeResult, LatLng

MISS = object()  # nothing usable cached (vs a cached "not found", which is None)


async def lookup(
    session: AsyncSession, address_key: str, provider: str, now: datetime
) -> GeocodeResult | None | object:
    row = await session.scalar(
        select(GeocodeCache)
        .where(
            GeocodeCache.address_key == address_key,
            GeocodeCache.provider == provider,
            GeocodeCache.expires_at > now,
        )
        .order_by(GeocodeCache.fetched_at.desc())
        .limit(1)
    )
    if row is None:
        return MISS
    if not row.found or row.lat is None or row.lng is None:
        return None
    return GeocodeResult(LatLng(row.lat, row.lng), row.confidence or 0.0, provider, row.pincode)


async def store(
    session: AsyncSession,
    address_key: str,
    provider: str,
    result: GeocodeResult | None,
    now: datetime,
    ttl_s: int,
) -> None:
    # ON CONFLICT DO NOTHING: two workers storing the same answer at the same instant is
    # harmless (and needs no UPDATE privilege, which the app role doesn't have).
    await session.execute(
        pg_insert(GeocodeCache)
        .values(
            address_key=address_key,
            provider=provider,
            fetched_at=now,
            found=result is not None,
            lat=result.location.lat if result else None,
            lng=result.location.lng if result else None,
            confidence=result.confidence if result else None,
            pincode=result.pincode if result else None,
            expires_at=now + timedelta(seconds=ttl_s),
        )
        .on_conflict_do_nothing()
    )
