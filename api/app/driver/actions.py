"""What the driver does on the road (#16): start a route, complete a stop, end the route
(#60). Called by app/api/v1/driver.py, each inside the request's transaction.

The app sends these from an outbox, possibly long after they happened and possibly twice:
- **Idempotent:** each action carries a client-generated `clientActionId`. The first answer is
  stored (`driver_actions`) and a resend gets it back, without acting again. An advisory lock
  on the ID serializes two copies arriving at once.
- **Phone times, clamped:** when it happened comes from the phone, kept between the route's
  start (or day) and now. Over an hour between happening and reaching the server marks it
  `synced_late` for the dispatcher. A real update is never refused for being late.
- **First outcome wins:** a stop already completed (by another action) answers 409
  `stop_already_completed` with its current state.

Starting a route locks the plan row, the same lock a dispatcher's driver change or unpublish
takes, so they can't interleave: after a start both are refused (app/plans/publish.py).

A delivery names the photo the phone uploaded (app/storage.py). The photo must be this stop's
(by its key) and must be in the store as a JPEG within the size limit; otherwise 409
`photo_missing` and the app uploads it again. Cash collected that differs from the amount due is
recorded and flagged (`pod.cod_collected_paise` vs `orders.cod_amount_paise`), never refused.
The customer's code is checked the same way: a wrong or missing one is recorded
(`pod.code_status`, app/driver/codes.py), never refused. Starting a route asks for the codes to
be texted (`Result.send_codes_for`), once the start is committed.

Ending a route (#60) marks the stops not visited `not_attempted` and their orders
`carried_over` (a dispatcher replans them; no plan takes them on its own), and deletes the
route's remaining delivery codes. Ending twice gives the same summary. An outcome that reaches
the server after the end (the phone was offline) is still recorded on a `not_attempted` stop:
it really happened.

`driver_actions` and the logs hold IDs and statuses only; the note stays in `pod`, and the
customer's code is in none of them.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import and_, delete, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db.models import DeliveryCode, DriverAction, Order, Plan, Pod, Route, RouteStop
from app.driver import codes
from app.errors import AppError, field_error
from app.log import get_logger
from app.plans.demo_access import org_is_demo
from app.plans.edits import org_tz
from app.schemas import (
    CompleteRouteIn,
    CompleteStopIn,
    LatLng,
    PhotoUpload,
    RouteCompleted,
    RouteStarted,
    StartRouteIn,
    StopCompleted,
)
from app.storage import (
    JPEG,
    PhotoStore,
    StorageUnavailable,
    new_photo_key,
    photo_key_for,
)

log = get_logger("app.driver")

LATE_AFTER = timedelta(hours=1)
DONE_STOP_STATUSES = ("delivered", "failed", "skipped")
# Stops still to visit when a route ends (#60): they become not_attempted.
OPEN_STOP_STATUSES = ("pending", "arrived")
# Orders still on the road when their route ends: they become carried_over.
ON_ROUTE_ORDER_STATUSES = ("assigned", "out_for_delivery")


@dataclass(frozen=True)
class Result:
    status_code: int
    body: dict[str, Any]
    # The route that just started: text its customers their codes once this is committed.
    # Never stored, so a resend of the start doesn't text them again.
    send_codes_for: uuid.UUID | None = None


def clamp(at: datetime | None, lo: datetime, hi: datetime) -> datetime:
    """The phone's time, kept within [lo, hi]; `hi` when the phone sent none."""
    if at is None:
        return hi
    if at.tzinfo is None:  # no offset: treat as UTC rather than guess
        at = at.replace(tzinfo=ZoneInfo("UTC"))
    return max(lo, min(at, hi))


def is_late(happened: datetime, now: datetime) -> bool:
    return now - happened > LATE_AFTER


def _day_bounds(day: date, tz: ZoneInfo) -> tuple[datetime, datetime]:
    start = datetime.combine(day, time.min, tzinfo=tz)
    return start, start + timedelta(days=1) - timedelta(microseconds=1)


def _utc(at: datetime | None) -> datetime | None:
    """Answers always say UTC: a resend must look exactly like the first answer."""
    return at.astimezone(UTC) if at is not None else None


def _point(loc: LatLng | None) -> str | None:
    return f"SRID=4326;POINT({loc.lng} {loc.lat})" if loc else None


async def _replay(
    s: AsyncSession,
    org_id: uuid.UUID,
    client_action_id: uuid.UUID,
    kind: str,
    target: uuid.UUID,
) -> Result | None:
    """The stored answer for a resend, after taking this action ID's lock."""
    await s.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
        {"k": f"driver_action:{org_id}:{client_action_id}"},
    )
    seen = await s.scalar(
        select(DriverAction).where(
            DriverAction.org_id == org_id, DriverAction.client_action_id == client_action_id
        )
    )
    if seen is None:
        return None
    same = seen.kind == kind and target in (seen.route_id, seen.route_stop_id)
    if not same:
        raise AppError(
            "this clientActionId was already used for another action",
            code="client_action_conflict",
            status_code=409,
        )
    return Result(seen.status_code, seen.response)


async def _remember(
    s: AsyncSession,
    *,
    org_id: uuid.UUID,
    user_id: uuid.UUID,
    client_action_id: uuid.UUID,
    kind: str,
    happened_at: datetime,
    synced_late: bool,
    result: Result,
    route_id: uuid.UUID | None = None,
    route_stop_id: uuid.UUID | None = None,
) -> Result:
    s.add(
        DriverAction(
            org_id=org_id, client_action_id=client_action_id, user_id=user_id, kind=kind,
            route_id=route_id, route_stop_id=route_stop_id, happened_at=happened_at,
            synced_late=synced_late, status_code=result.status_code, response=result.body,
        )
    )  # fmt: skip
    await s.flush()
    return result


def _route_body(route: Route, synced_late: bool) -> dict[str, Any]:
    out = RouteStarted(
        route_id=route.id,
        status=route.status,
        started_at=_utc(route.started_at),
        synced_late=synced_late,
    )
    return out.model_dump(mode="json", by_alias=True)


async def _my_route_locked(
    s: AsyncSession, org_id: uuid.UUID, driver_id: uuid.UUID, route_id: uuid.UUID
) -> tuple[Plan, Route]:
    """The driver's route and its plan, both locked, in a published plan."""
    not_yours = AppError("route not found", code="not_found", status_code=404)
    found = await s.scalar(
        select(Route.plan_id).where(Route.org_id == org_id, Route.id == route_id)
    )
    if found is None:
        raise not_yours
    # Plan first, then the route: the order a dispatcher's driver change locks them in.
    plan = await s.scalar(
        select(Plan).where(Plan.org_id == org_id, Plan.id == found).with_for_update()
    )
    route = await s.scalar(
        select(Route).where(Route.org_id == org_id, Route.id == route_id).with_for_update()
    )
    if plan is None or route is None or route.driver_id != driver_id:
        raise not_yours
    if plan.demo_kind == "practice":
        raise not_yours  # a demo practice plan (#20) never reaches a driver  # someone else's, or moved to another driver
    if plan.status != "published":
        raise AppError(
            "this route was withdrawn by dispatch", code="route_withdrawn", status_code=409
        )
    return plan, route


async def start_route(
    s: AsyncSession,
    *,
    org_id: uuid.UUID,
    user_id: uuid.UUID,
    driver_id: uuid.UUID,
    route_id: uuid.UUID,
    body: StartRouteIn,
    now: datetime,
) -> Result:
    kind = "start_route"
    replay = await _replay(s, org_id, body.client_action_id, kind, route_id)
    if replay is not None:
        return replay

    plan, route = await _my_route_locked(s, org_id, driver_id, route_id)

    tz = await org_tz(s, org_id)
    today = now.astimezone(tz).date()
    day_start, day_end = _day_bounds(plan.plan_date, tz)
    if plan.plan_date > today:
        raise AppError("this route is for a later day", code="route_not_today", status_code=409)
    if plan.plan_date < today:
        # Late sync: only a start that happened on the route's own day (phone time).
        tapped = body.started_at
        if tapped is None or clamp(tapped, day_start, now).astimezone(tz).date() != plan.plan_date:
            raise AppError(
                "this route was for an earlier day", code="route_not_today", status_code=409
            )
    started_at = clamp(body.started_at, day_start, min(now, day_end))
    late = is_late(started_at, now)

    if route.status == "planned" and route.started_at is None:
        route.status, route.started_at = "in_progress", started_at
        await s.execute(
            update(Order)
            .where(
                Order.org_id == org_id,
                Order.status == "assigned",
                Order.id.in_(
                    select(RouteStop.order_id).where(
                        RouteStop.org_id == org_id, RouteStop.route_id == route.id
                    )
                ),
            )
            .values(status="out_for_delivery")
        )
        log.info("route started", route_id=str(route.id), synced_late=late)
        result = Result(200, _route_body(route, late), send_codes_for=route.id)
    else:
        # Already started (another action, or the console): nothing to do, same answer.
        result = Result(200, _route_body(route, late))
    return await _remember(
        s, org_id=org_id, user_id=user_id, client_action_id=body.client_action_id, kind=kind,
        happened_at=started_at, synced_late=late, result=result, route_id=route.id,
    )  # fmt: skip


async def _completed_body(
    s: AsyncSession, org_id: uuid.UUID, route: Route, synced_late: bool
) -> dict[str, Any]:
    rows = await s.execute(
        select(RouteStop.status, func.count())
        .where(RouteStop.org_id == org_id, RouteStop.route_id == route.id)
        .group_by(RouteStop.status)
    )
    counts: dict[str, int] = {status: n for status, n in rows}
    cash = await s.scalar(
        select(func.coalesce(func.sum(Pod.cod_collected_paise), 0))
        .join(RouteStop, and_(RouteStop.org_id == Pod.org_id, RouteStop.id == Pod.route_stop_id))
        .where(Pod.org_id == org_id, RouteStop.route_id == route.id, Pod.outcome == "delivered")
    )
    out = RouteCompleted(
        route_id=route.id, status=route.status, completed_at=_utc(route.completed_at),
        delivered=counts.get("delivered", 0), failed=counts.get("failed", 0),
        not_attempted=counts.get("not_attempted", 0), cash_collected_paise=int(cash or 0),
        synced_late=synced_late,
    )  # fmt: skip
    return out.model_dump(mode="json", by_alias=True)


async def complete_route(
    s: AsyncSession,
    *,
    org_id: uuid.UUID,
    user_id: uuid.UUID,
    driver_id: uuid.UUID,
    route_id: uuid.UUID,
    body: CompleteRouteIn,
    now: datetime,
) -> Result:
    """End of the day (#60). Stops not visited become not_attempted, their orders
    carried_over; the route's delivery codes are deleted. Ending a route that has already
    ended changes nothing and answers the same summary."""
    kind = "complete_route"
    replay = await _replay(s, org_id, body.client_action_id, kind, route_id)
    if replay is not None:
        return replay
    plan, route = await _my_route_locked(s, org_id, driver_id, route_id)
    if route.started_at is None:
        raise AppError(
            "start the route before ending it", code="route_not_started", status_code=409
        )
    # A visitor's invented orders (#146) are never replanned: cancelled, not carried over.
    left_status = "cancelled" if plan.demo_kind == "visitor" else "carried_over"

    if route.status == "completed":
        completed_at = route.completed_at or now
    else:
        completed_at = clamp(body.completed_at, route.started_at, now)
        open_stops = select(RouteStop.id).where(
            RouteStop.org_id == org_id,
            RouteStop.route_id == route.id,
            RouteStop.status.in_(OPEN_STOP_STATUSES),
        )
        await s.execute(
            update(Order)
            .where(
                Order.org_id == org_id,
                Order.status.in_(ON_ROUTE_ORDER_STATUSES),
                Order.id.in_(
                    select(RouteStop.order_id).where(
                        RouteStop.org_id == org_id,
                        RouteStop.route_id == route.id,
                        RouteStop.status.in_(OPEN_STOP_STATUSES),
                    )
                ),
            )
            .values(status=left_status)
        )
        left = (
            await s.execute(
                update(RouteStop)
                .where(RouteStop.org_id == org_id, RouteStop.id.in_(open_stops))
                .values(status="not_attempted")
                .execution_options(synchronize_session=False)
            )
        ).rowcount
        # No customer will be asked for a code any more.
        await s.execute(
            delete(DeliveryCode).where(
                DeliveryCode.org_id == org_id,
                DeliveryCode.route_stop_id.in_(
                    select(RouteStop.id).where(
                        RouteStop.org_id == org_id, RouteStop.route_id == route.id
                    )
                ),
            )
        )
        route.status, route.completed_at = "completed", completed_at
        await s.flush()
        log.info(
            "route completed", route_id=str(route.id), not_attempted=left,
            synced_late=is_late(completed_at, now),
        )  # fmt: skip
    late = is_late(completed_at, now)
    result = Result(200, await _completed_body(s, org_id, route, late))
    return await _remember(
        s, org_id=org_id, user_id=user_id, client_action_id=body.client_action_id, kind=kind,
        happened_at=completed_at, synced_late=late, result=result, route_id=route.id,
    )  # fmt: skip


def _invalid(field: str, message: str) -> AppError:
    return field_error(field, message, code="validation_error", status_code=422)


def _validate_outcome(body: CompleteStopIn) -> tuple[str | None, str | None]:
    """(failure reason, note) after checking the fields fit the outcome."""
    if body.outcome == "delivered":
        for name, value in (("failureReason", body.failure_reason), ("note", body.note)):
            if value is not None:
                raise _invalid(name, "only for failed deliveries")
        return None, None  # the photo is checked once the stop is known (#146: visitors)
    for name, value in (
        ("photoKey", body.photo_key),
        ("codCollectedPaise", body.cod_collected_paise),
        ("customerCode", body.customer_code),
    ):
        if value is not None:
            raise _invalid(name, "only for deliveries")
    if body.failure_reason is None:
        raise field_error(
            "failureReason", "choose why the delivery failed", code="validation_error",
            status_code=422,
        )  # fmt: skip
    note = (body.note or "").strip() or None
    if body.failure_reason == "other" and note is None:
        raise field_error(
            "note", "a note is required for 'other'", code="validation_error", status_code=422
        )
    return body.failure_reason, note


def _stop_body(stop: RouteStop, synced_late: bool) -> dict[str, Any]:
    out = StopCompleted(
        stop_id=stop.id, status=stop.status, completed_at=_utc(stop.completed_at),
        failure_reason=stop.failure_reason, synced_late=synced_late,
    )  # fmt: skip
    return out.model_dump(mode="json", by_alias=True)


async def complete_stop(
    s: AsyncSession,
    *,
    org_id: uuid.UUID,
    user_id: uuid.UUID,
    driver_id: uuid.UUID,
    stop_id: uuid.UUID,
    body: CompleteStopIn,
    now: datetime,
    photos: PhotoStore,
    settings: Settings,
) -> Result:
    kind = "complete_stop"
    replay = await _replay(s, org_id, body.client_action_id, kind, stop_id)
    if replay is not None:
        return replay
    reason, note = _validate_outcome(body)

    found = (
        await s.execute(
            select(RouteStop, Route)
            .join(Route, and_(Route.org_id == RouteStop.org_id, Route.id == RouteStop.route_id))
            .where(RouteStop.org_id == org_id, RouteStop.id == stop_id)
            .with_for_update(of=RouteStop)
        )
    ).first()
    if found is None or found[1].driver_id != driver_id:
        raise AppError("stop not found", code="not_found", status_code=404)
    stop, route = found
    demo_kind = await s.scalar(
        select(Plan.demo_kind).where(Plan.org_id == org_id, Plan.id == route.plan_id)
    )
    # #146: a visitor's photo stays on their phone; the demo's sample photo stands in for it.
    sample_photo = body.outcome == "delivered" and body.photo_key is None and demo_kind == "visitor"
    if body.outcome == "delivered" and body.photo_key is None and not sample_photo:
        raise _invalid("photoKey", "take a photo of the delivery")
    if body.photo_key is not None and not photo_key_for(body.photo_key, org_id, stop.id):
        raise _invalid("photoKey", "this photo isn't for this stop")
    # A completed route still takes a late outcome for a stop it never saw (not_attempted).
    if route.status not in ("in_progress", "completed") or route.started_at is None:
        raise AppError(
            "start the route before completing its stops", code="route_not_started",
            status_code=409,
        )  # fmt: skip
    if stop.status in DONE_STOP_STATUSES:
        raise AppError(
            f"this stop was already recorded as {stop.status}",
            code="stop_already_completed",
            status_code=409,
            details=[{
                "loc": ["path", "stopId"], "message": f"already {stop.status}",
                "type": "stop_already_completed", "status": stop.status,
                "completedAt": stop.completed_at.isoformat() if stop.completed_at else None,
            }],
        )  # fmt: skip

    captured_at = clamp(body.captured_at, route.started_at, now)
    arrived_at = clamp(body.arrived_at, route.started_at, captured_at) if body.arrived_at else None
    late = is_late(captured_at, now)
    outcome = body.outcome
    cod_due = cod_collected = code_status = None
    photo_key = body.photo_key
    if outcome == "delivered":
        if sample_photo:
            photo_key = await _sample_photo(photos, org_id, stop.id)
        else:
            await _check_photo(photos, body.photo_key, settings.photo_max_bytes)
        cod_due = await s.scalar(
            select(Order.cod_amount_paise).where(Order.org_id == org_id, Order.id == stop.order_id)
        )
        cod_collected = body.cod_collected_paise
        if cod_due and cod_collected is None:
            raise _invalid("codCollectedPaise", "enter the cash collected")
        code_status = await codes.code_status_on_delivery(
            s, settings, org_id, stop.id, body.customer_code
        )
    await codes.forget(s, org_id, stop.id)
    s.add(
        Pod(
            org_id=org_id, route_stop_id=stop.id, outcome=outcome, failure_reason=reason,
            note=note, photo_key=photo_key, cod_collected_paise=cod_collected,
            code_status=code_status, captured_at=captured_at, arrived_at=arrived_at,
            # #146: no real GPS from a demo org's drivers.
            location=None if await org_is_demo(s, org_id) else _point(body.location),
            synced_late=late, client_action_id=body.client_action_id,
        )
    )  # fmt: skip
    stop.status, stop.completed_at, stop.failure_reason = outcome, captured_at, reason
    stop.arrived_at = arrived_at or stop.arrived_at
    await s.execute(
        update(Order)
        .where(Order.org_id == org_id, Order.id == stop.order_id)
        .values(status=outcome)
    )
    cash_differs = cod_collected is not None and cod_collected != (cod_due or 0)
    log.info(
        f"stop {outcome}", stop_id=str(stop.id), reason=reason, synced_late=late,
        cash_differs=cash_differs, code_status=code_status,
    )  # fmt: skip
    result = Result(200, _stop_body(stop, late))
    return await _remember(
        s, org_id=org_id, user_id=user_id, client_action_id=body.client_action_id, kind=kind,
        happened_at=captured_at, synced_late=late, result=result, route_stop_id=stop.id,
    )  # fmt: skip


SAMPLE_PHOTO = Path(__file__).parent.parent / "assets" / "demo-pod.jpg"


async def _sample_photo(photos: PhotoStore, org_id: uuid.UUID, stop_id: uuid.UUID) -> str:
    """Store the demo's sample photo as this visitor stop's photo (#146)."""
    key = new_photo_key(org_id, stop_id)
    try:
        await photos.upload(key, SAMPLE_PHOTO.read_bytes())
    except Exception as e:
        log.warning("photo store unavailable", error=str(e)[:200])
        raise AppError(
            "can't save the photo right now; try again", code="storage_unavailable",
            status_code=503,
        ) from e  # fmt: skip
    return key


async def _check_photo(photos: PhotoStore, key: str | None, max_bytes: int) -> None:
    assert key is not None  # _validate_outcome
    try:
        found = await photos.stat(key)
    except StorageUnavailable as e:
        log.warning("photo store unavailable", error=str(e)[:200])
        raise AppError(
            "can't check the photo right now; try again", code="storage_unavailable",
            status_code=503,
        ) from e  # fmt: skip
    if found is None or found.size > max_bytes or found.content_type != JPEG:
        raise field_error(
            "photoKey", "the photo hasn't been uploaded; upload it again",
            code="photo_missing", status_code=409,
        )  # fmt: skip


async def photo_upload(
    s: AsyncSession,
    photos: PhotoStore,
    *,
    org_id: uuid.UUID,
    driver_id: uuid.UUID,
    stop_id: uuid.UUID,
    max_bytes: int,
    ttl_s: int,
    now: datetime,
) -> PhotoUpload:
    """A presigned upload for a photo of this driver's stop (one key, JPEG, size-limited)."""
    found = (
        await s.execute(
            select(RouteStop.status, Route.driver_id)
            .join(Route, and_(Route.org_id == RouteStop.org_id, Route.id == RouteStop.route_id))
            .where(RouteStop.org_id == org_id, RouteStop.id == stop_id)
        )
    ).first()
    if found is None or found.driver_id != driver_id:
        raise AppError("stop not found", code="not_found", status_code=404)
    if found.status in DONE_STOP_STATUSES:
        raise AppError(
            f"this stop was already recorded as {found.status}",
            code="stop_already_completed", status_code=409,
        )  # fmt: skip
    key = new_photo_key(org_id, stop_id)
    up = photos.presign_upload(key, max_bytes=max_bytes, ttl_s=ttl_s, now=now)
    return PhotoUpload(
        key=key, url=up.url, fields=up.fields, expires_at=up.expires_at, max_bytes=max_bytes
    )
