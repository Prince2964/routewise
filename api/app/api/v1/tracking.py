"""Live tracking (#17). Driver role only.

    POST /v1/tracking/pings   a batch of GPS pings from the phone (at most 500)

See app/tracking.py: pings are stored in `gps_pings` (a resend is ignored by device and time),
and the newest is published to the org's live channel after the commit.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Request

from app import tracking
from app.api.v1.driver import driver_of
from app.auth.deps import Now, TenantSession, require_role
from app.auth.tokens import AccessClaims
from app.deps import get_resources
from app.log import get_logger
from app.plans.demo_access import org_is_demo
from app.schemas import LivePosition, PingBatchIn, PingsAccepted

log = get_logger("app.tracking")
router = APIRouter(prefix="/tracking", tags=["tracking"])
DriverUser = Annotated[AccessClaims, Depends(require_role("driver"))]


@router.post(
    "/pings",
    response_model=PingsAccepted,
    summary="Store a batch of GPS pings and publish the newest to the live map",
)
async def post_pings(
    body: PingBatchIn,
    claims: DriverUser,
    session: TenantSession,
    request: Request,
    background: BackgroundTasks,
    now: Now,
) -> PingsAccepted:
    driver = await driver_of(session, claims)
    if await org_is_demo(session, claims.org_id):
        # #146: no real GPS from a demo org's drivers (visitors trying the app, Play review).
        # Answered like pings too old to trust, so the app drops them and moves on.
        n = len(body.pings)
        return PingsAccepted(received=n, stored=0, duplicates=0, ignored=n)
    result = await tracking.ingest(
        session, org_id=claims.org_id, driver_id=driver.id, body=body, now=now
    )
    if result.latest is not None:
        # Background tasks run after the response, so after the commit.
        background.add_task(_publish, request, claims.org_id, result.latest)
    return result.accepted


async def _publish(request: Request, org_id: uuid.UUID, pos: LivePosition) -> None:
    prefix = request.app.state.settings.redis_key_prefix
    try:
        await tracking.publish(get_resources(request).redis, prefix, org_id, pos)
    except Exception as exc:  # noqa: BLE001 - the pings are stored; the live map misses one
        log.warning("live position not published", error=type(exc).__name__)
