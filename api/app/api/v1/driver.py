"""The driver app's API (#15). Driver role only; console roles get 403.

    GET  /v1/driver/today                  today's route with its stops in order, or `route: null`
    POST /v1/driver/routes/{id}/start      start my route (#16)
    POST /v1/driver/routes/{id}/complete   end my route (#60)
    POST /v1/driver/stops/{id}/complete    record a stop's outcome (#16)
    POST /v1/driver/stops/{id}/photo-upload   a presigned upload for its photo
    POST /v1/driver/stops/{id}/check-code     does the customer's code match? (3 wrong tries)
    POST /v1/driver/stops/{id}/customer-code  text the customer a new code

Start, complete and end come from the app's outbox: idempotent by `clientActionId`, with phone
times (see app/driver/actions.py). The code endpoints are online only (app/driver/codes.py).

A route is in a driver's app when its plan is `published`, the plan's date is today in the
org's timezone and `routes.driver_id` is that driver (see app/plans/publish.py). A dispatcher
can still change the driver or unpublish until the route starts, so a route can disappear: the
app shows it as withdrawn when it had one cached for the same date.

The response carries an ETag (over the driver, the route and everything but `serverTime`), so a
refresh on a slow network sends `If-None-Match` and gets an empty 304 when nothing changed. The
driver is part of the tag, so one driver's ETag never earns another driver a 304, and
`Cache-Control: private, no-cache` keeps shared caches from storing it.

Once the route has ended (#60), `today` still returns it, for the end-of-day summary, but
without the customers' names, phones, addresses, landmarks, pins and notes: statuses and
amounts only.

The customer's delivery code (#16) is never part of any response here: it goes to the customer
by SMS when the route starts, and only its HMAC is stored.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Request, Response
from fastapi.responses import JSONResponse
from geoalchemy2 import Geometry
from sqlalchemy import and_, case, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import Now, TenantSession, require_role
from app.auth.tokens import AccessClaims
from app.config import Settings
from app.db.models import (
    Address,
    DeliveryCode,
    Depot,
    Driver,
    Order,
    Plan,
    Pod,
    Route,
    RouteStop,
    Vehicle,
)
from app.driver import actions, codes
from app.driver.visitor import visitor_code
from app.errors import AppError
from app.log import get_logger
from app.plans.demo_access import org_is_demo
from app.plans.edits import org_tz
from app.schemas import (
    CodeCheck,
    CodeCheckIn,
    CodeSent,
    CompleteRouteIn,
    CompleteStopIn,
    DriverDepot,
    DriverRoute,
    DriverStop,
    DriverToday,
    LatLng,
    PhotoUpload,
    RouteCompleted,
    RouteStarted,
    StartRouteIn,
    StopCompleted,
    VehicleSummary,
)

log = get_logger("app.driver")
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
    s: AsyncSession, org_id: uuid.UUID, driver_id: uuid.UUID, day: date, settings: Settings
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
                # A demo practice plan (#20) never reaches a driver.
                Plan.demo_kind.is_distinct_from("practice"),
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
    # Ended (#60): the customers' details are no longer needed on the phone.
    ended = route.status == "completed"
    is_visitor = plan.demo_kind == "visitor"  # #146: invented customers; the app shows codes
    stops = [
        DriverStop(
            id=st.id,
            sequence=st.sequence,
            status=st.status,
            order_id=o.id,
            external_ref=o.external_ref,
            customer_name=None if ended else o.customer_name,
            customer_phone=None if ended else o.customer_phone,
            address=None if ended else a.raw_text,
            landmark=None if ended else a.landmark,
            pincode=None if ended else a.pincode,
            location=None if ended else _point(lat, lng),
            time_window_start_s=o.time_window_start_s,
            time_window_end_s=o.time_window_end_s,
            planned_arrival_s=st.planned_arrival_s,
            planned_departure_s=st.planned_departure_s,
            demand=o.demand,
            cod_amount_paise=o.cod_amount_paise,
            notes=None if ended else o.notes,
            completed_at=st.completed_at,
            code_sent=bool(code_sent),
            cod_collected_paise=cod_collected,
            demo_code=visitor_code(settings, org_id, st.id)
            if is_visitor and code_sent and st.status not in codes.DONE_STOP_STATUSES
            else None,
        )
        for st, o, a, lat, lng, code_sent, cod_collected in await s.execute(
            select(
                RouteStop,
                Order,
                Address,
                func.ST_Y(g),
                func.ST_X(g),
                DeliveryCode.sent_at.is_not(None),
                Pod.cod_collected_paise,
            )
            .join(Order, and_(Order.org_id == RouteStop.org_id, Order.id == RouteStop.order_id))
            .join(Address, and_(Address.org_id == Order.org_id, Address.id == Order.address_id))
            .outerjoin(
                DeliveryCode,
                and_(
                    DeliveryCode.org_id == RouteStop.org_id,
                    DeliveryCode.route_stop_id == RouteStop.id,
                ),
            )
            .outerjoin(Pod, and_(Pod.org_id == RouteStop.org_id, Pod.route_stop_id == RouteStop.id))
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
        stops=stops, demo=await org_is_demo(s, org_id), visitor=is_visitor,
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
        route=await todays_route(
            session, claims.org_id, driver.id, day, request.app.state.settings
        ),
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
    route_id: uuid.UUID,
    body: StartRouteIn,
    claims: DriverUser,
    session: TenantSession,
    request: Request,
    background: BackgroundTasks,
    now: Now,
) -> JSONResponse:
    driver = await driver_of(session, claims)
    result = await actions.start_route(
        session, org_id=claims.org_id, user_id=claims.user_id, driver_id=driver.id,
        route_id=route_id, body=body, now=now,
    )  # fmt: skip
    if result.send_codes_for is not None:
        # Background tasks run after the response, so after the commit: the job finds the route.
        for job in ("send_delivery_codes", "send_tracking_links"):
            background.add_task(_queue, request, job, claims.org_id, result.send_codes_for)
    return JSONResponse(result.body, status_code=result.status_code)


async def _queue(request: Request, job: str, org_id: uuid.UUID, route_id: uuid.UUID) -> None:
    """Customer texts (#16 codes, #18 tracking links). The driver's action already succeeded,
    so a queue failure is logged, never raised (the driver can resend a code)."""
    try:
        await request.app.state.jobs.enqueue(job, org_id=str(org_id), route_id=str(route_id))
    except Exception as exc:  # noqa: BLE001
        log.error("customer texts not queued", job=job, route_id=str(route_id),
                  error=type(exc).__name__)  # fmt: skip


@router.post(
    "/routes/{route_id}/complete",
    response_model=RouteCompleted,
    summary="End my route (idempotent by clientActionId)",
    responses={409: {"description": "route_not_started, route_withdrawn"}},
)
async def complete_route(
    route_id: uuid.UUID,
    body: CompleteRouteIn,
    claims: DriverUser,
    session: TenantSession,
    now: Now,
) -> JSONResponse:
    driver = await driver_of(session, claims)
    result = await actions.complete_route(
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
    background: BackgroundTasks,
    now: Now,
) -> JSONResponse:
    driver = await driver_of(session, claims)
    result = await actions.complete_stop(
        session, org_id=claims.org_id, user_id=claims.user_id, driver_id=driver.id,
        stop_id=stop_id, body=body, now=now, photos=request.app.state.photo_store,
        settings=request.app.state.settings,
    )  # fmt: skip
    if result.status_code < 300:
        route_id = await session.scalar(
            select(RouteStop.route_id).where(
                RouteStop.org_id == claims.org_id, RouteStop.id == stop_id
            )
        )
        if route_id is not None:  # after the commit: tell the next customer they're next (#18)
            background.add_task(_queue, request, "notify_next_stop", claims.org_id, route_id)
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


@router.post(
    "/stops/{stop_id}/check-code",
    response_model=CodeCheck,
    summary="Check the customer's delivery code (3 wrong tries lock it)",
    responses={409: {"description": "stop_already_completed"}},
)
async def check_code(
    stop_id: uuid.UUID, body: CodeCheckIn, claims: DriverUser, session: TenantSession,
    request: Request,
) -> CodeCheck:  # fmt: skip
    driver = await driver_of(session, claims)
    return await codes.check_code(
        session, request.app.state.settings, org_id=claims.org_id, driver_id=driver.id,
        stop_id=stop_id, code=body.code,
    )  # fmt: skip


@router.post(
    "/stops/{stop_id}/customer-code",
    response_model=CodeSent,
    summary="Text the customer a new delivery code",
    responses={
        409: {"description": "route_not_started, stop_already_completed, no_customer_phone"},
        429: {"description": "code_sent_recently (wait a minute), too_many_codes"},
        503: {"description": "sms_unavailable: the text couldn't be sent (retry)"},
    },
)
async def resend_code(
    stop_id: uuid.UUID, claims: DriverUser, session: TenantSession, request: Request, now: Now
) -> CodeSent:
    driver = await driver_of(session, claims)
    return await codes.resend_code(
        session, request.app.state.settings, sms=request.app.state.sms_sender,
        demo_sms=request.app.state.demo_sms_sender, org_id=claims.org_id, driver_id=driver.id,
        stop_id=stop_id, now=now,
    )  # fmt: skip
