"""Every database query auth needs, in one place.

These lookups run before the org is known (login by email, OTP by phone, refresh by token
hash), so once RLS is on (#9) they must go through one narrowly scoped SECURITY DEFINER
function or role. Keep them here so #9 can change how they run without touching endpoints.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.tokens import hash_refresh_token, new_refresh_token
from app.db.models import RefreshToken, User


async def user_by_email(session: AsyncSession, email: str) -> User | None:
    return await session.scalar(select(User).where(User.email == email.strip().lower()))


async def active_driver_by_phone(session: AsyncSession, phone: str) -> User | None:
    return await session.scalar(
        select(User).where(User.phone == phone, User.role == "driver", User.is_active)
    )


async def user_by_id(session: AsyncSession, user_id: uuid.UUID) -> User | None:
    return await session.get(User, user_id)


async def mark_login(
    session: AsyncSession, user: User, now: datetime, new_hash: str | None = None
) -> None:
    user.last_login_at = now
    if new_hash is not None:
        user.password_hash = new_hash


# --------------------------------------------------------------------------- refresh tokens


async def issue_refresh_token(
    session: AsyncSession,
    *,
    user: User,
    now: datetime,
    ttl_s: int,
    family_id: uuid.UUID | None = None,
    user_agent: str | None = None,
) -> str:
    """Store a new refresh token (a new family unless `family_id` is given); return it."""
    raw = new_refresh_token()
    session.add(
        RefreshToken(
            org_id=user.org_id,
            user_id=user.id,
            family_id=family_id or uuid.uuid4(),
            token_hash=hash_refresh_token(raw),
            expires_at=now + timedelta(seconds=ttl_s),
            user_agent=(user_agent or "")[:256] or None,
        )
    )
    await session.flush()
    return raw


class RotateResult(Enum):
    ROTATED = "rotated"  # the current token: retired and replaced
    GRACE = "grace"  # retired within the grace window: a fresh pair in the same family
    REUSED = "reused"  # retired outside the window: the family is now revoked
    INVALID = "invalid"  # unknown, expired, revoked, or the user is inactive


@dataclass(frozen=True)
class Rotation:
    result: RotateResult
    user: User | None = None
    refresh_token: str | None = None


async def rotate_refresh_token(
    session: AsyncSession,
    raw: str,
    *,
    now: datetime,
    ttl_s: int,
    grace_s: int,
    user_agent: str | None = None,
) -> Rotation:
    """Exchange a refresh token for a new one. The row is locked (FOR UPDATE), so two
    concurrent refreshes with the same token are handled one after the other.

    For REUSED the family is revoked in this transaction: the caller must commit it (return a
    response rather than raise)."""
    row = await session.scalar(
        select(RefreshToken)
        .where(RefreshToken.token_hash == hash_refresh_token(raw))
        .with_for_update()
    )
    if row is None or row.revoked_at is not None or row.expires_at <= now:
        return Rotation(RotateResult.INVALID)

    user = await session.get(User, row.user_id)
    if user is None or not user.is_active:
        await revoke_family(session, row.family_id, now)
        return Rotation(RotateResult.INVALID)

    if row.replaced_at is None:
        row.replaced_at = now
        result = RotateResult.ROTATED
    elif now - row.replaced_at <= timedelta(seconds=grace_s):
        result = RotateResult.GRACE
    else:
        await revoke_family(session, row.family_id, now)
        return Rotation(RotateResult.REUSED, user=user)

    new = await issue_refresh_token(
        session,
        user=user,
        now=now,
        ttl_s=ttl_s,
        family_id=row.family_id,
        user_agent=user_agent,
    )
    return Rotation(result, user=user, refresh_token=new)


async def revoke_family(session: AsyncSession, family_id: uuid.UUID, now: datetime) -> None:
    await session.execute(
        update(RefreshToken)
        .where(RefreshToken.family_id == family_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )


async def revoke_by_token(session: AsyncSession, raw: str, now: datetime) -> bool:
    """Logout: revoke the family the token belongs to. False if the token is unknown."""
    family = await session.scalar(
        select(RefreshToken.family_id).where(RefreshToken.token_hash == hash_refresh_token(raw))
    )
    if family is None:
        return False
    await revoke_family(session, family, now)
    return True


async def revoke_all_for_user(session: AsyncSession, user_id: uuid.UUID, now: datetime) -> int:
    """Revoke every refresh token the user has (call when a user is deactivated, #10).
    Access tokens already issued stay valid until they expire (at most access_token_ttl_s)."""
    result = await session.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    return result.rowcount or 0
