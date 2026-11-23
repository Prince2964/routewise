"""The driver app's API (#15). Driver role only; console roles get 403.

    GET  /v1/driver/today                  today's route with its stops in order, or `route: null`
    POST /v1/driver/routes/{id}/start      start my route (#16)
    POST /v1/driver/stops/{id}/complete    record a stop's outcome (#16; failed only, for now)

The two POSTs come from the app's outbox: idempotent by `clientActionId`, with phone times
(see app/driver/actions.py).

A route is in a driver's app when its plan is `published`, the plan's date is today in the
org's timezone and `routes.driver_id` is that driver (see app/plans/publish.py). A dispatcher
can still change the driver or unpublish until the route starts, so a route can disappear: the
app shows it as withdrawn when it had one cached for the same date.

The response carries an ETag (over the driver, the route and everything but `serverTime`), so a
refresh on a slow network sends `If-None-Match` and gets an empty 304 when nothing changed. The
driver is part of the tag, so one driver's ETag never earns another driver a 304, and
`Cache-Control: private, no-cache` keeps shared caches from storing it.

The customer's delivery code (#16) is never part of any response here.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from geoalchemy2 import Geometry
from sqlalchemy import and_, case, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import Now, TenantSession, require_role
from app.auth.tokens import AccessClaims
from app.db.models import Address, Depot, Driver, Order, Plan, Route, RouteStop, Vehicle
from app.driver import actions
from app.errors import AppError
from app.plans.edits import org_tz
from app.schemas import (
    CompleteStopIn,
    DriverDepot,
    DriverRoute,
    DriverStop,
    DriverToday,
    LatLng,
    PhotoUpload,
    RouteStarted,
    StartRouteIn,
    StopCompleted,
    VehicleSummary,
)

router = APIRouter(prefix="/driver", tags=["driver"])
DriverUser = Annotated[AccessClaims, Depends(require_role("driver"))]


async def driver_of(s: AsyncSession, claims: AccessClaims) -> Driver:
    driver = await s.scalar(
        select(Driver).where(Driver.org_id == claims.org_id, Driver.user_id == claims.user_id)
    )
    if driver is None:
        raise AppError(
            "no driver profile is linked to this user", code="not_found", status_code=404
        )
    return driver


def _point(lat: float | None, lng: float | None) -> LatLng | None:
    return LatLng(lat=lat, lng=lng) if lat is not None and lng is not None else None


async def todays_route(
    s: AsyncSession, org_id: uuid.UUID, driver_id: uuid.UUID, day: date
) -> DriverRoute | None:
    """The driver's route for `day`. Publishing allows a driver on one route per plan, but two
    published plans (two depots) could both use them: then the route in progress comes first,
    then one not yet started, then the earliest planned start."""
    found = (
        await s.execute(
            select(Route, Plan, Vehicle)
            .join(Plan, and_(Plan.org_id == Route.org_id, Plan.id == Route.plan_id))
            .join(Vehicle, and_(Vehicle.org_id == Route.org_id, Vehicle.id == Route.vehicle_id))
            .where(
                Route.org_id == org_id,
                Route.driver_id == driver_id,
                Plan.status == "published",
                Plan.plan_date == day,
            )
            .order_by(
                case((Route.status == "in_progress", 0), (Route.status == "planned", 1), else_=2),
                Route.planned_start_s.asc().nulls_last(),
                Route.id,
            )
            .limit(1)
        )
    ).first()
    if found is None:
        return None
    route, plan, van = found

    dg = cast(Depot.location, Geometry)
    depot, d_lat, d_lng = (
        await s.execute(
            select(Depot, func.ST_Y(dg), func.ST_X(dg)).where(
                Depot.org_id == org_id, Depot.id == plan.depot_id
            )
        )
    ).one()

    g = cast(Address.location, Geometry)
    stops = [
        DriverStop(
            id=st.id,
            sequence=st.sequence,
            status=st.status,
            order_id=o.id,
            external_ref=o.external_ref,
            customer_name=o.customer_name,
            customer_phone=o.customer_phone,
            address=a.raw_text,
            landmark=a.landmark,
            pincode=a.pincode,
            location=_point(lat, lng),
            time_window_start_s=o.time_window_start_s,
            time_window_end_s=o.time_window_end_s,
            planned_arrival_s=st.planned_arrival_s,
            planned_departure_s=st.planned_departure_s,
            demand=o.demand,
            cod_amount_paise=o.cod_amount_paise,
            notes=o.notes,
            completed_at=st.completed_at,
        )
        for st, o, a, lat, lng in await s.execute(
            select(RouteStop, Order, Address, func.ST_Y(g), func.ST_X(g))
            .join(Order, and_(Order.org_id == RouteStop.org_id, Order.id == RouteStop.order_id))
            .join(Address, and_(Address.org_id == Order.org_id, Address.id == Order.address_id))
            .where(RouteStop.org_id == org_id, RouteStop.route_id == route.id)
            .order_by(RouteStop.sequence)
        )
    ]
    return DriverRoute(
        id=route.id, plan_id=plan.id, status=route.status, started_at=route.started_at,
        completed_at=route.completed_at,
        vehicle=VehicleSummary(id=van.id, registration_number=van.registration_number,
                               vehicle_type=van.vehicle_type),
        depot=DriverDepot(id=depot.id, name=depot.name, address=depot.address,
                          location=_point(d_lat, d_lng)),
        planned_start_s=route.planned_start_s, planned_end_s=route.planned_end_s,
        planned_distance_m=route.planned_distance_m, planned_duration_s=route.planned_duration_s,
        stops=stops,
    )  # fmt: skip


def etag_of(driver_id: uuid.UUID, body: DriverToday) -> str:
    """Scoped to the driver and the route as well as the content: two drivers with identical
    bodies (both `route: null`, say) still get different tags."""
    content = {
        "driver": str(driver_id),
        "route": str(body.route.id) if body.route else None,
        "body": body.model_dump(mode="json", by_alias=True, exclude={"server_time"}),
    }
    digest = hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()
    return f'"{digest[:32]}"'


def matches(if_none_match: str | None, etag: str) -> bool:
    if not if_none_match:
        return False
    tags = {t.strip().removeprefix("W/") for t in if_none_match.split(",")}
    return etag in tags or "*" in tags


@router.get(
    "/today",
    response_model=DriverToday,
    summary="Today's route for the signed-in driver",
    responses={304: {"description": "Not modified (If-None-Match matched the ETag)"}},
)
async def today(claims: DriverUser, session: TenantSession, request: Request, now: Now) -> Response:
    driver = await driver_of(session, claims)
    tz = await org_tz(session, claims.org_id)
    day = now.astimezone(tz).date()
    body = DriverToday(
        date=day,
        timezone=tz.key,
        server_time=now,
        route=await todays_route(session, claims.org_id, driver.id, day),
    )
    etag = etag_of(driver.id, body)
    # private: personal data (customer names, phones, addresses); no-cache: always revalidate.
    headers = {"ETag": etag, "Cache-Control": "private, no-cache"}
    if matches(request.headers.get("if-none-match"), etag):
        return Response(status_code=304, headers=headers)
    return JSONResponse(body.model_dump(mode="json", by_alias=True), headers=headers)


@router.post(
    "/routes/{route_id}/start",
    response_model=RouteStarted,
    summary="Start my route (idempotent by clientActionId)",
)
async def start_route(
    route_id: uuid.UUID, body: StartRouteIn, claims: DriverUser, session: TenantSession, now: Now
) -> JSONResponse:
    driver = await driver_of(session, claims)
    result = await actions.start_route(
        session, org_id=claims.org_id, user_id=claims.user_id, driver_id=driver.id,
        route_id=route_id, body=body, now=now,
    )  # fmt: skip
    return JSONResponse(result.body, status_code=result.status_code)


@router.post(
    "/stops/{stop_id}/complete",
    response_model=StopCompleted,
    summary="Record a stop's outcome (idempotent by clientActionId)",
    responses={
        409: {"description": "route_not_started, stop_already_completed, photo_missing"},
        503: {"description": "storage_unavailable: the photo store can't be reached (retry)"},
    },
)
async def complete_stop(
    stop_id: uuid.UUID,
    body: CompleteStopIn,
    claims: DriverUser,
    session: TenantSession,
    request: Request,
    now: Now,
) -> JSONResponse:
    driver = await driver_of(session, claims)
    result = await actions.complete_stop(
        session, org_id=claims.org_id, user_id=claims.user_id, driver_id=driver.id,
        stop_id=stop_id, body=body, now=now, photos=request.app.state.photo_store,
        max_bytes=request.app.state.settings.photo_max_bytes,
    )  # fmt: skip
    return JSONResponse(result.body, status_code=result.status_code)


@router.post(
    "/stops/{stop_id}/photo-upload",
    response_model=PhotoUpload,
    summary="A presigned upload for a delivery photo of my stop (JPEG, size-limited)",
    responses={409: {"description": "stop_already_completed"}},
)
async def photo_upload(
    stop_id: uuid.UUID, claims: DriverUser, session: TenantSession, request: Request, now: Now
) -> PhotoUpload:
    driver = await driver_of(session, claims)
    settings = request.app.state.settings
    return await actions.photo_upload(
        session, request.app.state.photo_store, org_id=claims.org_id, driver_id=driver.id,
        stop_id=stop_id, max_bytes=settings.photo_max_bytes, ttl_s=settings.photo_upload_ttl_s,
        now=now,
    )  # fmt: skip
