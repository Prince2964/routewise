"""Org users (admin). Deactivating a user revokes their refresh tokens at once
(`revoke_all_for_user`); their access token stops working when it expires (15 min)."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import func, select

from app.api.v1.fleet import flush, not_found
from app.auth import repository as auth_repo
from app.auth.deps import Now, TenantSession, require_role
from app.auth.tokens import AccessClaims
from app.db.models import Driver, User
from app.errors import AppError
from app.schemas import UserListItem, UserUpdate

router = APIRouter(tags=["users"])

Admin = Annotated[AccessClaims, Depends(require_role("org_admin"))]


@router.get("/users", response_model=list[UserListItem], summary="Org users (admin)")
async def list_users(claims: Admin, session: TenantSession) -> list[UserListItem]:
    users = await session.scalars(
        select(User).where(User.org_id == claims.org_id).order_by(User.name, User.id)
    )
    return [UserListItem.model_validate(u, from_attributes=True) for u in users]


@router.patch("/users/{user_id}", response_model=UserListItem, summary="Activate or deactivate")
async def update_user(
    user_id: uuid.UUID, body: UserUpdate, claims: Admin, session: TenantSession, now: Now
) -> UserListItem:
    user = await session.scalar(
        select(User).where(User.org_id == claims.org_id, User.id == user_id)
    )
    if user is None:
        raise not_found("user")
    if not body.is_active and user.is_active:
        if user.id == claims.user_id:
            raise AppError(
                "you can't deactivate your own account", code="conflict", status_code=409
            )
        if user.role == "org_admin":
            admins = await session.scalar(
                select(func.count()).where(
                    User.org_id == claims.org_id, User.role == "org_admin", User.is_active
                )
            )
            if admins <= 1:
                raise AppError(
                    "an org needs at least one active admin", code="conflict", status_code=409
                )
    driver = (
        await session.scalar(
            select(Driver).where(Driver.org_id == claims.org_id, Driver.user_id == user.id)
        )
        if user.role == "driver"
        else None
    )
    was_active = user.is_active
    user.is_active = body.is_active
    if driver is not None:
        driver.is_active = body.is_active
    # Reactivating fails here if the email or phone is now active in another org.
    await flush(session)
    if was_active and not body.is_active:
        await auth_repo.revoke_all_for_user(session, user.id, now)
    return UserListItem.model_validate(user, from_attributes=True)
