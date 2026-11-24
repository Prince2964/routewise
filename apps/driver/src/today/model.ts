/**
 * Today's route, as the screens show it. Pure functions (no React, no I/O) so they're easy to
 * test.
 *
 * Clock times on the wire are seconds since midnight in the org's timezone, so they're shown
 * as they are, with no timezone conversion on the phone.
 */
import type { TFunction } from "i18next";
import type { DriverRoute, DriverStop, DriverToday, Paise, RouteStopStatus } from "@routewise/shared";

const DONE: ReadonlySet<RouteStopStatus> = new Set(["delivered", "failed", "skipped", "not_attempted"]);

export function isDone(stop: DriverStop): boolean {
  return DONE.has(stop.status);
}

export function progress(route: DriverRoute): { done: number; total: number } {
  return { done: route.stops.filter(isDone).length, total: route.stops.length };
}

/** A cash amount recorded on a delivery that isn't what was due. */
export type CashMismatch = { stop: DriverStop; duePaise: Paise; collectedPaise: Paise };

export type DaySummary = {
  delivered: number;
  failed: number;
  /** Not visited: still to do (before End route), or not attempted (after). */
  notAttempted: number;
  /**
   * Cash to hand in: the sum of what was recorded on deliveries. null when it can't be known
   * yet: a delivery with cash due has no amount on the phone (a route saved before the server
   * sent `codCollectedPaise`). Never a wrong 0.
   */
  cashPaise: Paise | null;
  cashMismatches: CashMismatch[];
};

/** The end-of-day summary (#60). */
export function daySummary(route: DriverRoute): DaySummary {
  const out: DaySummary = { delivered: 0, failed: 0, notAttempted: 0, cashPaise: null, cashMismatches: [] };
  let cash = 0;
  let unknown = false;
  for (const stop of route.stops) {
    if (stop.status === "delivered") {
      out.delivered += 1;
      const collected = stop.codCollectedPaise ?? null;
      // Cash was due, so an amount was recorded: missing here means "not known on the phone".
      if (collected === null && stop.codAmountPaise > 0) unknown = true;
      if (collected !== null) cash += collected;
      if (collected !== null && collected !== stop.codAmountPaise) {
        out.cashMismatches.push({ stop, duePaise: stop.codAmountPaise, collectedPaise: collected });
      }
    } else if (stop.status === "failed") {
      out.failed += 1;
    } else {
      out.notAttempted += 1;
    }
  }
  out.cashPaise = unknown ? null : cash;
  return out;
}

/** The first stop still to do, in route order. */
export function nextStop(route: DriverRoute): DriverStop | null {
  return route.stops.find((s) => !isDone(s)) ?? null;
}

/** 34200 -> "9:30 AM" (12-hour clock, the usual one in India). */
export function formatClock(t: TFunction, secondsSinceMidnight: number): string {
  const minutes = Math.floor(secondsSinceMidnight / 60) % (24 * 60);
  const h24 = Math.floor(minutes / 60);
  const m = minutes % 60;
  const h12 = h24 % 12 === 0 ? 12 : h24 % 12;
  return `${h12}:${String(m).padStart(2, "0")} ${t(h24 < 12 ? "time.am" : "time.pm")}`;
}

/** A phone clock time (Date) for "Updated 9:42 AM". */
export function formatDeviceTime(t: TFunction, d: Date): string {
  return formatClock(t, d.getHours() * 3600 + d.getMinutes() * 60);
}

export function formatWindow(t: TFunction, start: number | null, end: number | null): string | null {
  if (start !== null && end !== null) {
    return t("time.window", { start: formatClock(t, start), end: formatClock(t, end) });
  }
  if (start !== null) return t("time.from", { time: formatClock(t, start) });
  if (end !== null) return t("time.until", { time: formatClock(t, end) });
  return null;
}

/** 4990000 paise -> "₹49,900"; 12345 -> "₹123.45". Indian grouping (lakh, crore). */
export function formatRupees(paise: Paise): string {
  const negative = paise < 0;
  const abs = Math.abs(Math.trunc(paise));
  const rupees = Math.floor(abs / 100);
  const rest = abs % 100;
  const digits = String(rupees);
  const last3 = digits.slice(-3);
  const head = digits.slice(0, -3).replace(/\B(?=(\d{2})+(?!\d))/g, ",");
  const grouped = head ? `${head},${last3}` : last3;
  const out = rest ? `${grouped}.${String(rest).padStart(2, "0")}` : grouped;
  return `${negative ? "-" : ""}₹${out}`;
}

/**
 * Google Maps navigation (Maps URLs: they open the Google Maps app when it's installed, the
 * browser otherwise). The pin when there is one; the address otherwise.
 */
export function mapsUrl(stop: DriverStop): string {
  const destination = stop.location
    ? `${stop.location.lat},${stop.location.lng}`
    : [stop.address, stop.pincode].filter(Boolean).join(", ");
  // Built by hand: React Native's URLSearchParams is incomplete.
  const q = { api: "1", destination, travelmode: "driving", dir_action: "navigate" };
  const query = Object.entries(q)
    .map(([k, v]) => `${k}=${encodeURIComponent(v)}`)
    .join("&");
  return `https://www.google.com/maps/dir/?${query}`;
}

export function telUrl(phone: string): string {
  return `tel:${phone.replace(/[^\d+]/g, "")}`;
}

/**
 * Withdrawn (#15): the server only says "no route" (or a different one). The app had a route
 * for the same day, and the refresh no longer has it: unpublished, or moved to another driver
 * before it started.
 */
export function withdrawnRoute(previous: DriverToday | null, next: DriverToday): DriverRoute | null {
  const had = previous?.route;
  if (!had || previous.date !== next.date) return null;
  return next.route?.id === had.id ? null : had;
}
