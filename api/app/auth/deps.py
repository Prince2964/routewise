"""FastAPI dependencies: the signed-in user (from the Bearer access token) and role checks."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Coroutine
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.tokens import AccessClaims, TokenExpired, TokenInvalid, decode_access_token
from app.deps import get_resources, set_org, transaction
from app.errors import AppError

_bearer = HTTPBearer(auto_error=False, description="Access token from /v1/auth/login")


def utc_now() -> datetime:
    return datetime.now(UTC)


def now(request: Request) -> datetime:
    """The app's clock (replaceable in tests via create_app(clock=...))."""
    return request.app.state.clock()


def unauthorized(message: str, code: str = "unauthorized") -> AppError:
    return AppError(message, code=code, status_code=401, headers={"WWW-Authenticate": "Bearer"})


async def current_user(
    request: Request,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> AccessClaims:
    if creds is None or creds.scheme.lower() != "bearer":
        raise unauthorized("sign in required")
    try:
        return decode_access_token(request.app.state.settings, creds.credentials)
    except TokenExpired:
        raise unauthorized("access token expired; refresh it", code="token_expired") from None
    except TokenInvalid:
        raise unauthorized("invalid access token") from None


CurrentUser = Annotated[AccessClaims, Depends(current_user)]


def require_role(*roles: str) -> Callable[..., Coroutine[Any, Any, AccessClaims]]:
    """Dependency: the signed-in user, if their role is one of `roles`; 403 otherwise."""

    async def check(user: CurrentUser) -> AccessClaims:
        if user.role not in roles:
            raise AppError("your role can't do this", code="forbidden", status_code=403)
        return user

    return check


Now = Annotated[datetime, Depends(now)]


async def get_tenant_session(request: Request, user: CurrentUser) -> AsyncIterator[AsyncSession]:
    """One session and one transaction per request, scoped to the signed-in user's org.

    The org comes from the access token, never from the request. set_org runs as the first
    statement inside session.begin(), so every later query in the request sees only that org.
    """
    async with get_resources(request).sessions() as session, session.begin():
        await set_org(session, user.org_id)
        yield session


TenantSession = Annotated[AsyncSession, transaction(get_tenant_session)]
