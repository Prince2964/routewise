"""The console's live map connection (#17, ADR 0003): single-use tickets and the WebSocket stream.

The console keeps its tokens on the Next server (#28), so the browser can't authenticate a
WebSocket itself. The Next server asks for a ticket with the session's token
(POST /v1/live/tickets); the browser opens `/v1/live?ticket=...` within `live_ticket_ttl_s`.

- **Tickets** are random (256 bits). Redis keeps only their SHA-256, with the user, org and role,
  and `GETDEL` redeems one: a ticket works once, and a leaked URL is useless afterwards.
- **The connection** must come from an allowed console origin (`API_CORS_ORIGINS`): a browser
  always sends `Origin` on a WebSocket, so another site can't open one with a ticket it saw.
  The org always comes from the ticket, never from the request.
- **What it sends:** `{"type": "snapshot", "positions": [...]}` (each driver's last position,
  from app/tracking.py), then `{"type": "position", "position": {...}}` for each new one from
  the org's Redis channel. Never another org's: the channel is the org's.
- **Closing:** after `live_session_max_s` (as long as an access token lasts) with 4000; the
  page gets a new ticket and reconnects. A bad, used or expired ticket: 4401 (get a new one).
  Redis failing: 1011 (the page backs off and polls meanwhile).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import secrets
import uuid
from dataclasses import dataclass

import anyio
import anyio.abc
from redis.asyncio import Redis
from starlette.websockets import WebSocket, WebSocketDisconnect

from app import tracking
from app.log import get_logger

log = get_logger("app.live")

CLOSE_SESSION_ENDED = 4000
CLOSE_TICKET_INVALID = 4401
CLOSE_UNAVAILABLE = 1011


@dataclass(frozen=True)
class TicketClaims:
    user_id: uuid.UUID
    org_id: uuid.UUID
    role: str


def _key(prefix: str, ticket: str) -> str:
    return f"{prefix}live:ticket:{hashlib.sha256(ticket.encode()).hexdigest()}"


async def issue_ticket(redis: Redis, prefix: str, claims: TicketClaims, ttl_s: int) -> str:
    ticket = secrets.token_urlsafe(32)
    value = json.dumps(
        {"userId": str(claims.user_id), "orgId": str(claims.org_id), "role": claims.role}
    )
    await redis.set(_key(prefix, ticket), value, ex=ttl_s)
    return ticket


async def redeem_ticket(redis: Redis, prefix: str, ticket: str | None) -> TicketClaims | None:
    """The ticket's claims, once: a second redeem, an expired or a made-up ticket gives None."""
    if not ticket or len(ticket) > 128:
        return None
    raw = await redis.getdel(_key(prefix, ticket))
    if raw is None:
        return None
    data = json.loads(raw)
    return TicketClaims(uuid.UUID(data["userId"]), uuid.UUID(data["orgId"]), data["role"])


def _text(data: bytes | str) -> str:
    return data.decode() if isinstance(data, bytes) else data


async def stream(ws: WebSocket, redis: Redis, prefix: str, org_id: uuid.UUID, max_s: float) -> None:
    """Send the org's positions on an accepted socket until it closes or `max_s` passes."""
    pubsub = redis.pubsub(ignore_subscribe_messages=True)
    try:
        # Subscribe before reading the snapshot, so nothing published in between is missed
        # (a position in both is harmless: the page keeps the newest).
        await pubsub.subscribe(tracking.channel(prefix, org_id))
        positions = await tracking.last_positions(redis, prefix, org_id)
    except Exception as exc:  # noqa: BLE001 - Redis down: the page polls meanwhile
        log.warning("live stream unavailable", error=type(exc).__name__)
        await ws.close(CLOSE_UNAVAILABLE, "unavailable")
        await _close_quietly(pubsub)
        return
    snapshot = [p.model_dump(mode="json", by_alias=True) for p in positions]

    async def forward() -> None:
        await ws.send_text(json.dumps({"type": "snapshot", "positions": snapshot}))
        while True:
            msg = await pubsub.get_message(timeout=1.0)
            if msg is not None and msg["type"] == "message":
                # Our own JSON (app/tracking.py), passed on as it is.
                await ws.send_text('{"type":"position","position":' + _text(msg["data"]) + "}")

    async def until_closed(group: anyio.abc.TaskGroup) -> None:
        # The page sends nothing that matters; this only notices it going away.
        while (await ws.receive())["type"] != "websocket.disconnect":
            pass
        group.cancel_scope.cancel()

    failed: BaseException | None = None
    try:
        with anyio.move_on_after(max_s) as lifetime:
            try:
                async with anyio.create_task_group() as group:
                    group.start_soon(forward)
                    group.start_soon(until_closed, group)
            except* WebSocketDisconnect:
                pass  # the page went away while we were sending
            except* Exception as errors:  # noqa: BLE001 - Redis failing: close with 1011
                failed = errors.exceptions[0]
        if lifetime.cancelled_caught:
            await ws.close(CLOSE_SESSION_ENDED, "session_ended")
        elif failed is not None:
            log.warning("live stream failed", error=type(failed).__name__)
            with contextlib.suppress(Exception):
                await ws.close(CLOSE_UNAVAILABLE, "unavailable")
    finally:
        # Shielded: the server may be cancelling us, and the Redis connection must still go back.
        with anyio.CancelScope(shield=True):
            await _close_quietly(pubsub)


async def _close_quietly(pubsub) -> None:
    with contextlib.suppress(Exception):
        await pubsub.unsubscribe()
    with contextlib.suppress(Exception):
        await pubsub.aclose()
