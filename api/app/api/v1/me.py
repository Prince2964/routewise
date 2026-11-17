"""The signed-in user, plus one endpoint per role. Queries run in a TenantSession (row-level
security scoped to the token's org) and also filter by org_id explicitly, as a second layer."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import select

from app.auth.deps import CurrentUser, TenantSession, require_role, unauthorized
from app.auth.tokens import AccessClaims
from app.db.models import Driver, Org, User, Vehicle
from app.errors import AppError
from app.schemas import (
    DriverMeResponse,
    MeResponse,
    OrgOut,
    UserListItem,
    UserOut,
    VehicleRef,
)

router = APIRouter()

Console = Annotated[AccessClaims, Depends(require_role("org_admin", "dispatcher"))]
Admin = Annotated[AccessClaims, Depends(require_role("org_admin"))]
DriverUser = Annotated[AccessClaims, Depends(require_role("driver"))]


async def _org(session: TenantSession, org_id: uuid.UUID) -> Org:
    org = await session.get(Org, org_id)
    if org is None:
        raise unauthorized("unknown org")
    return org


@router.get("/me", response_model=MeResponse, tags=["me"], summary="The signed-in user and org")
async def me(claims: CurrentUser, session: TenantSession) -> MeResponse:
    user = await session.scalar(
        select(User).where(User.id == claims.user_id, User.org_id == claims.org_id)
    )
    if user is None or not user.is_active:
        raise unauthorized("this account no longer exists or is disabled")
    org = await _org(session, claims.org_id)
    return MeResponse(
        user=UserOut.model_validate(user, from_attributes=True),
        org=OrgOut.model_validate(org, from_attributes=True),
    )


@router.get("/org", response_model=OrgOut, tags=["org"], summary="Org details (console)")
async def get_org(claims: Console, session: TenantSession) -> OrgOut:
    return OrgOut.model_validate(await _org(session, claims.org_id), from_attributes=True)


@router.get(
    "/users", response_model=list[UserListItem], tags=["users"], summary="Org users (admin)"
)
async def list_users(claims: Admin, session: TenantSession) -> list[UserListItem]:
    users = await session.scalars(
        select(User).where(User.org_id == claims.org_id).order_by(User.name, User.id)
    )
    return [UserListItem.model_validate(u, from_attributes=True) for u in users]


@router.get(
    "/driver/me",
    response_model=DriverMeResponse,
    tags=["driver"],
    summary="The signed-in driver's profile",
)
async def driver_me(claims: DriverUser, session: TenantSession) -> DriverMeResponse:
    driver = await session.scalar(
        select(Driver).where(Driver.org_id == claims.org_id, Driver.user_id == claims.user_id)
    )
    if driver is None:
        raise AppError(
            "no driver profile is linked to this user", code="not_found", status_code=404
        )
    vehicle = None
    if driver.default_vehicle_id is not None:
        v = await session.scalar(
            select(Vehicle).where(
                Vehicle.org_id == claims.org_id, Vehicle.id == driver.default_vehicle_id
            )
        )
        vehicle = VehicleRef.model_validate(v, from_attributes=True) if v else None
    return DriverMeResponse(
        id=driver.id, name=driver.name, phone=driver.phone, default_vehicle=vehicle
    )
