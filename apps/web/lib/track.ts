// The customer's tracking page (#18): display maths over GET /v1/track/{token}. Pure, so it's
// tested alone. Customers read this, so it's plain words, no jargon.
import type { TrackStatus, TrackView } from "@routewise/shared";

import { clock } from "@/lib/format";

/** Poll while the delivery is still to come. */
export const POLL_MS = 30_000;

export function isFinal(status: TrackStatus): boolean {
  return status === "delivered" || status === "failed" || status === "not_delivered";
}

export const HEADLINES: Record<TrackStatus, string> = {
  scheduled: "Your order is scheduled for delivery",
  on_the_way: "Your order is on its way",
  next: "You're next!",
  delivered: "Delivered",
  failed: "We couldn't deliver your order",
  not_delivered: "Your order wasn't delivered today",
};

/** "12:25" from an ETA, rounded to the nearest 5 minutes (it's an estimate, not a promise). */
export function etaClock(etaS: number): string {
  const rounded = Math.round(etaS / 300) * 300;
  return clock(Math.min(rounded, 24 * 3600 - 300));
}

/** The line under the headline. */
export function detail(
  v: Pick<TrackView, "status" | "stopsBefore" | "etaS" | "timeWindow" | "date">,
  today: string,
): string | null {
  const when = v.date === today ? "" : ` on ${dayLabel(v.date)}`;
  switch (v.status) {
    case "scheduled":
    case "on_the_way":
    case "next": {
      const parts: string[] = [];
      if (v.etaS !== null) parts.push(`Arriving around ${etaClock(v.etaS)}${when}`);
      if (v.status === "on_the_way" && v.stopsBefore) {
        parts.push(`${v.stopsBefore} ${v.stopsBefore === 1 ? "stop" : "stops"} before yours`);
      }
      return parts.length ? parts.join(" · ") : null;
    }
    case "failed":
      return "The company will contact you to arrange another delivery.";
    case "not_delivered":
      return "It will be planned again. The company will let you know.";
    default:
      return null;
  }
}

export function windowLabel(w: TrackView["timeWindow"]): string | null {
  return w ? `${clock(w.startS)}–${clock(w.endS)}` : null;
}

/** "Mon, 8 Dec". */
export function dayLabel(iso: string): string {
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d)).toLocaleDateString("en-IN", {
    weekday: "short",
    day: "numeric",
    month: "short",
    timeZone: "UTC",
  });
}

/** "14:05" in the org's time zone. */
export function timeIn(iso: string, timeZone: string): string {
  return new Intl.DateTimeFormat("en-GB", { timeZone, hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).format(
    new Date(iso),
  );
}

/** Today's date in a time zone, "YYYY-MM-DD". */
export function dateIn(timeZone: string, now = new Date()): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone, year: "numeric", month: "2-digit", day: "2-digit" }).format(now);
}

/** "Updated just now" / "Updated 3 min ago" for the van's position. */
export function seenAgo(iso: string, now = Date.now()): string {
  const min = Math.floor((now - new Date(iso).getTime()) / 60_000);
  return min < 1 ? "just now" : `${min} min ago`;
}
