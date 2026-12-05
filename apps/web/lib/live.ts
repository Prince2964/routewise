import type { LatLng, LiveMessage, LivePosition } from "@routewise/shared";

/**
 * Live Ops (#17): the pure part. Positions come from the live WebSocket (a snapshot, then each
 * new one); the page keeps the newest per driver and shows how long ago each was seen.
 */

/** No ping for this long: the van's marker greys out and its row says when it was last seen. */
export const STALE_AFTER_MS = 5 * 60_000;

/** How long a marker takes to glide to a new position (pings come every 10 s while moving). */
export const GLIDE_MS = 1_000;

export type Positions = Record<string, LivePosition>;

/** Apply one message: the newest position per driver wins (a snapshot can overlap a live one). */
export function applyMessage(current: Positions, msg: LiveMessage): Positions {
  const incoming = msg.type === "snapshot" ? msg.positions : [msg.position];
  let next = current;
  for (const p of incoming) {
    const have = next[p.driverId];
    if (have && Date.parse(have.time) >= Date.parse(p.time)) continue;
    if (next === current) next = { ...current };
    next[p.driverId] = p;
  }
  return next;
}

/** A message from the socket, or null for anything we don't understand. */
export function parseMessage(data: unknown): LiveMessage | null {
  if (typeof data !== "string") return null;
  try {
    const m = JSON.parse(data) as Partial<LiveMessage> | null;
    if (m?.type === "snapshot" && Array.isArray(m.positions)) return m as LiveMessage;
    if (m?.type === "position" && m.position && typeof m.position === "object") return m as LiveMessage;
  } catch {
    // not JSON
  }
  return null;
}

export function isStale(time: string, now: number): boolean {
  return now - Date.parse(time) > STALE_AFTER_MS;
}

/** "just now", "3 min ago", "2 h ago", "yesterday" style, for the routes panel. */
export function lastSeen(time: string, now: number): string {
  const s = Math.max(0, Math.round((now - Date.parse(time)) / 1000));
  if (s < 60) return "just now";
  const m = Math.floor(s / 60);
  if (m < 60) return `${m} min ago`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h} h ago`;
  return `${Math.floor(h / 24)} d ago`;
}

/** Where a gliding marker is, `t` (0..1) of the way from `a` to `b` (ease-out). */
export function glide(a: LatLng, b: LatLng, t: number): LatLng {
  const k = t >= 1 ? 1 : t <= 0 ? 0 : 1 - (1 - t) ** 3;
  return { lat: a.lat + (b.lat - a.lat) * k, lng: a.lng + (b.lng - a.lng) * k };
}

/** Wait before reconnecting: 1, 2, 4 ... 30 s. */
export function reconnectDelayMs(attempt: number): number {
  return Math.min(30_000, 1_000 * 2 ** Math.max(0, attempt));
}

/** The socket's close codes (app/live.py): the session's time is up, or the ticket was refused. */
export const CLOSE_SESSION_OVER = 4000;
export const CLOSE_BAD_TICKET = 4401;
