# ADR 0003: Live map WebSocket authentication with single-use tickets

- **Status:** accepted
- **Date:** 2026-11-25
- **Issue:** #17

## Context

The console's live map needs vehicle positions pushed to the browser as drivers move (#17),
with a device-to-map lag of at most 15 s at p95. The API publishes each driver's newest position
on the org's Redis channel; something has to carry it to the browser over a WebSocket.

The console keeps its tokens on the server (#28). The access and refresh tokens live in httpOnly
cookies, Next route handlers call the API, and browser JavaScript never sees a token. So the
browser can't send `Authorization: Bearer …` on a WebSocket, and it can't put a token in the
URL either. The two options were:

1. **A short-lived, single-use ticket.** The Next server, which has the session, asks the API
   for a ticket. The browser opens the API's WebSocket with `?ticket=…`.
2. **A same-origin WebSocket proxy.** The browser connects to the console's own origin, and a
   proxy adds the token from the cookie and forwards to the API. Next route handlers can't
   upgrade a connection, so this needs a custom Next server or the hosting platform's proxy
   (#20), and every live connection would pass through the web tier.

## Decision

Option 1, a single-use ticket.

- **Getting a ticket.** The page POSTs to `/api/live/ticket` (a Next route handler, with the
  double-submit CSRF check and the Origin check every browser POST to us gets). The handler calls
  `POST /v1/live/tickets` with the session's access token (console roles only) and returns the
  ticket, its expiry and the WebSocket URL (`API_PUBLIC_URL`, or `API_URL`, as `ws(s)://`).
- **The ticket.** 256 random bits. Redis keeps only its SHA-256, with the user, org and role,
  for `LIVE_TICKET_TTL_S` (30 s). Connecting redeems it with `GETDEL`: it works once.
- **Connecting.** `GET /v1/live?ticket=…` as a WebSocket. The `Origin` header must be one of
  the console origins (`API_CORS_ORIGINS`); otherwise the handshake is refused (403) before the
  ticket is looked at. A missing, used or expired ticket closes with 4401. The org always comes
  from the ticket, never from the request.
- **What it streams.** A snapshot (each driver's last position, from the org's Redis hash), then
  each new position published on the org's channel. A connection only ever subscribes to its
  own org's channel.
- **How long it lasts.** At most `LIVE_SESSION_MAX_S` (15 minutes, the access token's
  lifetime), then it closes with 4000 and the page reconnects with a new ticket. That is when a
  signed-out or deactivated user loses the stream, the same as with an access token.
- **When it can't connect.** Redis failing closes with 1011. The page backs off and keeps the
  60 s polling it has today in the meantime.

**Why not the proxy.** It needs infrastructure we don't have yet (a custom server or #20's
proxy), it puts long-lived connections through the web tier, and it would hide the API's
WebSocket behind something that has to be configured the same way in every environment. The
ticket needs one small endpoint and works with any host.

**Why not a token in the URL.** URLs end up in logs and browser history. A ticket in the URL
is harmless after its one use and expires in 30 s anyway.

## Consequences

- The browser connects straight to the API, so the API's public URL must be reachable from
  the browser and its origin must be in `API_CORS_ORIGINS`. In dev that's `localhost:8000`
  from `localhost:3000`; opening the console by LAN IP needs that origin added.
- Each open connection holds one Redis pub/sub connection in the API process. That's fine for
  a few dispatchers per org. If it grows, one subscriber per org per process can fan out
  in memory.
- A ticket that leaks before it's used gives at most 30 s of one org's positions to whoever
  can also send an allowed `Origin`, which a browser on another site can't. Non-browser
  clients can fake `Origin`, so the ticket is what actually protects the stream.
- Tests: `api/tests/test_live.py` (single use, expiry, Origin, org isolation, the 15-minute
  close, Redis failing) and `apps/web/app/api/live-ticket-route.test.ts`.
