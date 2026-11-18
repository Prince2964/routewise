"""Build the configured geocoder (GEOCODER=pincode|fake|google|mappls|nominatim)."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.deps import set_org
from app.geocode import Centroid, FakeGeocoder, Geocoder, pincode_centroid
from app.geocode.http import LocalRateLimiter, RateLimiter
from app.geocode.providers import GoogleGeocoder, MapplsGeocoder, NominatimGeocoder


def make_geocoder(
    settings: Settings,
    sessions: async_sessionmaker[AsyncSession],
    org_id: uuid.UUID,
    *,
    redis: Redis | None = None,
    client: httpx.AsyncClient | None = None,
    provider: str | None = None,
) -> Geocoder | None:
    """`provider` overrides settings.geocoder (the bake-off). None means centroid-only."""
    name = provider or settings.geocoder
    if name == "pincode":
        return None
    if name == "fake":

        async def centroid(pincode: str) -> Centroid | None:
            async with sessions() as s, s.begin():
                await set_org(s, org_id)
                return await pincode_centroid(s, pincode)

        return FakeGeocoder(centroid)

    http = client or httpx.AsyncClient(timeout=settings.geocode_timeout_s)
    rps = settings.geocode_rps
    if name == "nominatim" and "nominatim.openstreetmap.org" in settings.nominatim_url:
        rps = min(rps, 1.0)  # the public server's usage policy
    kw: dict[str, Any] = {
        "limiter": RateLimiter(redis, f"{settings.redis_key_prefix}geocode:{name}", rps)
        if redis is not None
        else LocalRateLimiter(rps)
    }
    if name == "google":
        if not settings.google_maps_api_key:
            raise ValueError("GOOGLE_MAPS_API_KEY is not set")
        return GoogleGeocoder(http, settings.google_maps_api_key, **kw)
    if name == "mappls":
        return MapplsGeocoder(
            http,
            geocode_url=settings.mappls_geocode_url,
            token_url=settings.mappls_token_url,
            rest_key=settings.mappls_rest_key,
            client_id=settings.mappls_client_id,
            client_secret=settings.mappls_client_secret,
            **kw,
        )
    if name == "nominatim":
        return NominatimGeocoder(
            http, url=settings.nominatim_url, user_agent=settings.nominatim_user_agent, **kw
        )
    raise ValueError(f"unknown geocoder {name!r}")
