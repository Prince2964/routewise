"""The customer's tracking page (#18). Public: no login, the token is the key.

    GET /v1/track/{token}   404 unknown, 410 expired, 429 too many from one IP

See app/tracking_link.py for what it shows and hides.
"""

from __future__ import annotations

from fastapi import APIRouter, Request, Response

from app import tracking_link
from app.api.v1.auth import AppSettings, client_ip, enforce
from app.auth.deps import Now
from app.auth.ratelimit import RateLimiter
from app.deps import DbSession, RedisClient, set_org
from app.errors import AppError
from app.schemas import LatLng, TrackVan, TrackView, TrackWindow

router = APIRouter(tags=["tracking link"])


@router.get(
    "/track/{token}",
    response_model=TrackView,
    summary="A customer's delivery: status, ETA, van (public)",
    responses={404: {"description": "not_found"}, 410: {"description": "link_expired"}},
)
async def track(
    token: str,
    request: Request,
    response: Response,
    session: DbSession,
    redis: RedisClient,
    settings: AppSettings,
    now: Now,
) -> TrackView:
    limiter = RateLimiter(redis, settings.redis_key_prefix)
    await enforce(
        await limiter.hit(
            f"track:ip:{client_ip(request)}", settings.track_views_per_ip_per_minute, 60
        )
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    found = await tracking_link.find(session, token)
    if found is None:
        raise AppError("No such tracking link", code="not_found", status_code=404)
    if now >= found.expires_at:
        raise AppError("This tracking link has expired", code="link_expired", status_code=410)
    await set_org(session, found.org_id)
    v = await tracking_link.view(session, found, now)
    if now >= v.expires_at:  # an hour after the stop's outcome
        raise AppError("This tracking link has expired", code="link_expired", status_code=410)
    return TrackView(
        org_name=v.org_name, order_ref=v.order_ref, date=v.date, timezone=v.timezone,
        status=v.status, stops_before=v.stops_before, eta_s=v.eta_s,
        time_window=TrackWindow(start_s=v.window[0], end_s=v.window[1]) if v.window else None,
        completed_at=v.completed_at,
        destination=LatLng(lat=v.destination[0], lng=v.destination[1]) if v.destination else None,
        van=TrackVan(location=LatLng(lat=v.van.lat, lng=v.van.lng), time=v.van.time)
        if v.van else None,
        expires_at=v.expires_at,
    )  # fmt: skip
