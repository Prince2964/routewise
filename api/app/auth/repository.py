"""Every database query auth needs, in one place.

Login by email, OTP by phone and refresh/logout by token hash run before the org is known, and
row-level security hides every tenant row until it is. Each of them first calls a SECURITY
DEFINER lookup (migration 0003, owned by routewise_auth) that returns only (id, org_id), then
scopes the transaction to that org with set_org and does everything else under normal RLS.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum

from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.tokens import hash_refresh_token, new_refresh_token
from app.db.models import Org, RefreshToken, User
from app.deps import set_org


async def _lookup(
    session: AsyncSession, function: str, arg: object
) -> tuple[uuid.UUID, uuid.UUID] | None:
    """(id, org_id) from a pre-org lookup function; scopes the transaction to that org."""
    row = (
        await session.execute(text(f"SELECT id, org_id FROM {function}(:arg)"), {"arg": arg})
    ).first()
    if row is None:
        return None
    await set_org(session, row.org_id)
    return row.id, row.org_id


async def user_by_email(session: AsyncSession, email: str) -> User | None:
    """The *active* user with this email (unique among active users; inactive ones never match)."""
    found = await _lookup(session, "auth_find_user_by_email", email.strip().lower())
    return await session.get(User, found[0]) if found else None


async def active_driver_by_phone(session: AsyncSession, phone: str) -> User | None:
    found = await _lookup(session, "auth_find_active_driver_by_phone", phone)
    return await session.get(User, found[0]) if found else None


async def org_is_demo(session: AsyncSession, org_id: uuid.UUID) -> bool:
    """Whether the org is a demo org (invented data). Call after a lookup has scoped the
    transaction to that org."""
    return bool(await session.scalar(select(Org.is_demo).where(Org.id == org_id)))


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
    found = await _lookup(session, "auth_find_refresh_token", hash_refresh_token(raw))
    row = (
        await session.scalar(
            select(RefreshToken).where(RefreshToken.id == found[0]).with_for_update()
        )
        if found
        else None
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
    found = await _lookup(session, "auth_find_refresh_token", hash_refresh_token(raw))
    family = (
        await session.scalar(select(RefreshToken.family_id).where(RefreshToken.id == found[0]))
        if found
        else None
    )
    if family is None:
        return False
    await revoke_family(session, family, now)
    return True


async def revoke_all_for_user(session: AsyncSession, user_id: uuid.UUID, now: datetime) -> int:
    """Revoke every refresh token the user has (call when a user is deactivated, #10).
    Access tokens already issued stay valid until they expire (at most access_token_ttl_s).
    Runs in the caller's org-scoped session (an admin of the same org), so RLS applies."""
    result = await session.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    return result.rowcount or 0
