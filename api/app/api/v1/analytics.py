"""Analytics (#19). Console roles; drivers get 403.

    GET /v1/analytics?start=&end=[&depotId=&driverId=&vehicleId=]

The rules behind each number are in app/analytics.py.
"""

from __future__ import annotations

import uuid
from dataclasses import asdict
from datetime import date, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app import analytics
from app.auth.deps import TenantSession, require_role
from app.auth.tokens import AccessClaims
from app.errors import field_error
from app.schemas import (
    AnalyticsCounts,
    AnalyticsDay,
    AnalyticsDriver,
    AnalyticsOut,
    AnalyticsSavings,
    DriverRef,
    FailureReasonCount,
)

router = APIRouter(tags=["analytics"])
Console = Annotated[AccessClaims, Depends(require_role("org_admin", "dispatcher"))]


def _counts(c: analytics.Counts) -> dict:
    return asdict(c)


def _saved(s: analytics.Saved | None) -> AnalyticsSavings | None:
    return AnalyticsSavings(**asdict(s)) if s is not None else None


@router.get("/analytics", response_model=AnalyticsOut, summary="Km, deliveries and on-time %")
async def get_analytics(
    session: TenantSession,
    user: Console,
    start: date,
    end: date,
    depot_id: Annotated[uuid.UUID | None, Query(alias="depotId")] = None,
    driver_id: Annotated[uuid.UUID | None, Query(alias="driverId")] = None,
    vehicle_id: Annotated[uuid.UUID | None, Query(alias="vehicleId")] = None,
) -> AnalyticsOut:
    if end < start:
        raise field_error(
            "end", "The end date is before the start date.", code="invalid_range", status_code=422
        )
    if (end - start).days + 1 > analytics.MAX_DAYS:
        raise field_error(
            "end",
            f"Choose at most {analytics.MAX_DAYS} days.",
            code="invalid_range",
            status_code=422,
        )
    rep = await analytics.report(
        session, user.org_id, start, end,
        depot_id=depot_id, driver_id=driver_id, vehicle_id=vehicle_id,
    )  # fmt: skip
    days = []
    for i in range((end - start).days + 1):
        day = start + timedelta(days=i)
        saved = None
        if rep.daily_saved is not None:
            saved = _saved(rep.daily_saved.get(day, analytics.Saved()))
        days.append(
            AnalyticsDay(date=day, savings=saved, **_counts(rep.daily.get(day, analytics.Counts())))
        )
    drivers = sorted(rep.drivers.items(), key=lambda kv: -kv[1][1].planned_distance_m)
    return AnalyticsOut(
        start=start, end=end, timezone=rep.timezone,
        totals=AnalyticsCounts(**_counts(rep.totals)),
        savings=_saved(rep.saved),
        daily=days,
        drivers=[
            AnalyticsDriver(
                driver=DriverRef(id=did, name=name or "?") if did else None, **_counts(c)
            )
            for did, (name, c) in drivers
        ],
        failure_reasons=[
            FailureReasonCount(reason=r, count=n)
            for r, n in sorted(rep.failure_reasons.items(), key=lambda kv: -kv[1])
        ],
    )  # fmt: skip
