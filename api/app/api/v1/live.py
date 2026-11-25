"""The console's live map (#17, ADR 0003; see app/live.py).

POST /v1/live/tickets   a single-use ticket for the WebSocket (console roles; the Next
                        server asks for it with the session's token)
WS   /v1/live?ticket=   the org's vehicle positions: a snapshot, then each new one
"""

from __future__ import annotations

from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Request, WebSocket

from app import live
from app.auth.deps import Now, require_role
from app.auth.tokens import AccessClaims
from app.deps import get_resources
from app.log import get_logger
from app.schemas import LiveTicket

log = get_logger("app.live")
router = APIRouter(tags=["live"])
Console = Annotated[AccessClaims, Depends(require_role("org_admin", "dispatcher"))]


@router.post(
    "/live/tickets",
    response_model=LiveTicket,
    status_code=201,
    summary="A single-use ticket to open the live map's WebSocket",
)
async def create_ticket(claims: Console, request: Request, now: Now) -> LiveTicket:
    settings = request.app.state.settings
    ticket = await live.issue_ticket(
        get_resources(request).redis,
        settings.redis_key_prefix,
        live.TicketClaims(claims.user_id, claims.org_id, claims.role),
        settings.live_ticket_ttl_s,
    )
    return LiveTicket(ticket=ticket, expires_at=now + timedelta(seconds=settings.live_ticket_ttl_s))


@router.websocket("/live")
async def live_positions(ws: WebSocket) -> None:
    settings = ws.app.state.settings
    if ws.headers.get("origin") not in settings.cors_origins:
        # Before accepting: the handshake gets a 403. Only a page on another site gets here.
        log.warning("live connection refused", reason="origin")
        await ws.close(code=1008)
        return
    redis = ws.app.state.resources.redis
    prefix = settings.redis_key_prefix
    await ws.accept()
    try:
        claims = await live.redeem_ticket(redis, prefix, ws.query_params.get("ticket"))
    except Exception as exc:  # noqa: BLE001 - Redis down
        log.warning("live ticket not checked", error=type(exc).__name__)
        await ws.close(live.CLOSE_UNAVAILABLE, "unavailable")
        return
    if claims is None:
        await ws.close(live.CLOSE_TICKET_INVALID, "ticket_invalid")
        return
    await live.stream(ws, redis, prefix, claims.org_id, settings.live_session_max_s)
