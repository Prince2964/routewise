import type { LatLng, LivePosition } from "@routewise/shared";

import type { NumberedRoute } from "@/lib/planner";

/**
 * Live Ops alerts (#87): the ones the live positions and the plan's progress already support.
 * Pure: the page recomputes them every 15 s and on each position, so an alert clears on its own
 * once its condition ends. Phase 2 adds running late (live ETA) and off-route.
 *
 * - no_signal: a route in progress whose van hasn't sent a position for over 5 minutes (or
 *   none at all since it started).
 * - long_idle: a van in progress that hasn't moved (100 m, `stillSince` from the API) for
 *   over 15 minutes, and isn't at one of its stops or the depot.
 * - missed_window: a stop still to do whose time window has closed (plan day, IST).
 */

export const NO_SIGNAL_MS = 5 * 60_000;
export const LONG_IDLE_MS = 15 * 60_000;
/** Within this of a stop or the depot, standing still is work, not idling. */
export const AT_STOP_M = 150;

export type AlertKind = "no_signal" | "long_idle" | "missed_window";

export type LiveAlert = {
  /** Stable while the same episode lasts: a dismissed alert stays dismissed until it recurs. */
  id: string;
  kind: AlertKind;
  routeId: string;
  n: number;
  vehicle: string;
  driver: string | null;
  /** Epoch ms: when the condition started. */
  since: number;
  /** missed_window: the stop's order number. */
  stopRef?: string;
};

const OPEN = new Set(["pending", "arrived"]);

/** Metres between two points (haversine; plenty for "is it at the stop"). */
export function distanceM(a: LatLng, b: LatLng): number {
  const r = 6_371_000;
  const rad = Math.PI / 180;
  const dLat = (b.lat - a.lat) * rad;
  const dLng = (b.lng - a.lng) * rad;
  const h = Math.sin(dLat / 2) ** 2 + Math.cos(a.lat * rad) * Math.cos(b.lat * rad) * Math.sin(dLng / 2) ** 2;
  return 2 * r * Math.asin(Math.sqrt(h));
}

/** Epoch ms of `s` seconds after midnight IST on `date` (YYYY-MM-DD). */
export function istTime(date: string, s: number): number {
  return Date.parse(`${date}T00:00:00+05:30`) + s * 1000;
}

export function computeAlerts({
  routes,
  positionOf,
  depot,
  date,
  now,
}: {
  routes: NumberedRoute[];
  positionOf: (route: NumberedRoute["route"]) => LivePosition | null;
  depot: LatLng;
  /** The plan's day, YYYY-MM-DD (IST). */
  date: string;
  now: number;
}): LiveAlert[] {
  const out: LiveAlert[] = [];
  for (const { n, route } of routes) {
    const base = {
      routeId: route.id,
      n,
      vehicle: route.vehicle.registrationNumber ?? `R${n}`,
      driver: route.driver?.name ?? null,
    };
    if (route.status === "in_progress") {
      const p = positionOf(route);
      const seen = p ? Date.parse(p.time) : route.startedAt ? Date.parse(route.startedAt) : null;
      if (seen !== null && now - seen > NO_SIGNAL_MS) {
        out.push({ ...base, id: `no_signal:${route.id}:${seen}`, kind: "no_signal", since: seen });
      } else if (p?.stillSince) {
        const still = Date.parse(p.stillSince);
        const places = [depot, ...route.stops.flatMap((s) => (s.location ? [s.location] : []))];
        const atAStop = places.some((x) => distanceM(x, p.location) <= AT_STOP_M);
        if (now - still > LONG_IDLE_MS && !atAStop) {
          out.push({ ...base, id: `long_idle:${route.id}:${still}`, kind: "long_idle", since: still });
        }
      }
    }
    if (route.status === "planned" || route.status === "in_progress") {
      for (const s of route.stops) {
        if (!OPEN.has(s.status) || s.timeWindowEndS === null) continue;
        const closed = istTime(date, s.timeWindowEndS);
        if (now > closed) {
          out.push({
            ...base,
            id: `missed_window:${s.id}`,
            kind: "missed_window",
            since: closed,
            stopRef: s.externalRef,
          });
        }
      }
    }
  }
  // Newest first.
  return out.sort((a, b) => b.since - a.since);
}

/** "No signal for 12 min", "Idle for 20 min", "Missed window · AWB1048" */
export function alertTitle(a: LiveAlert, now: number): string {
  const mins = Math.max(1, Math.round((now - a.since) / 60_000));
  const span = mins < 60 ? `${mins} min` : `${Math.floor(mins / 60)} h ${mins % 60} min`;
  if (a.kind === "no_signal") return `No signal for ${span}`;
  if (a.kind === "long_idle") return `Not moving for ${span}`;
  return `Window closed ${span} ago · ${a.stopRef}`;
}
