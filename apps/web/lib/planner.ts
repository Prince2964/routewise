// Route Planner (#13) display maths: pure, so it's unit-tested without a map.
import type {
  CodeStatus,
  FailureReason,
  Job,
  PlanDetail,
  PlanProgress,
  PlanRoute,
  PlanSummary,
  PlanWarning,
  RouteStop,
  UnservedReason,
} from "@routewise/shared";

import { formatRupees } from "@/lib/format";

/** 642300 -> "642 km"; 4230 -> "4.2 km". */
export function formatKm(meters: number): string {
  const km = meters / 1000;
  return km < 10 ? `${km.toFixed(1)} km` : `${Math.round(km).toLocaleString("en-IN")} km`;
}

/** 14700 -> "4h 05m"; 2700 -> "45m". */
export function formatDuration(seconds: number): string {
  const total = Math.round(seconds / 60);
  const h = Math.floor(total / 60);
  const m = total % 60;
  return h ? `${h}h ${String(m).padStart(2, "0")}m` : `${m}m`;
}

/** Van hours across the plan: 277200 -> "77h total"; under 10 hours, with minutes. */
export function formatTotalTime(seconds: number): string {
  return `${seconds >= 10 * 3600 ? `${Math.round(seconds / 3600)}h` : formatDuration(seconds)} total`;
}

/** Rough rupees for "≈ ₹2,400": nearest ₹100 from ₹1,000, else nearest ₹10. */
export function approxRupees(paise: number): string {
  const rupees = paise / 100;
  const step = rupees >= 1000 ? 100 : 10;
  return formatRupees(Math.round(rupees / step) * step * 100);
}

/**
 * "34% fewer km · ≈ ₹2,400 saved · +2 stops served · 1 van fewer", or null. The API leaves
 * `savings` out when the plan served fewer stops than the baseline; each part is only shown
 * when it's a gain.
 */
export function savingsText(plan: Pick<PlanSummary, "savings">): string | null {
  const s = plan.savings;
  if (!s) return null;
  const parts: string[] = [];
  if (s.distanceM > 0 && s.percent > 0) {
    const pct = s.percent < 1 ? s.percent.toFixed(1) : String(Math.round(s.percent));
    parts.push(`${pct}% fewer km`);
    if (s.rupeesPaise > 0) parts.push(`≈ ${approxRupees(s.rupeesPaise)} saved`);
  }
  if (s.extraStops > 0) parts.push(`+${s.extraStops} ${s.extraStops === 1 ? "stop" : "stops"} served`);
  if (s.vansSaved > 0) parts.push(`${s.vansSaved} ${s.vansSaved === 1 ? "van" : "vans"} fewer`);
  return parts.length ? parts.join(" · ") : null;
}

/** What the savings compare against, for the tooltip next to them. */
export function savingsExplainer(costPerKmPaise: number, costPerVehicleDayPaise: number): string {
  const rates = [
    costPerKmPaise > 0 ? `${formatRupees(costPerKmPaise)} per km` : null,
    costPerVehicleDayPaise > 0 ? `${formatRupees(costPerVehicleDayPaise)} per van-day` : null,
  ].filter(Boolean);
  return (
    "Compared with nearest-neighbour planning (each van always drives to the closest " +
    "remaining stop) on the same orders and vans. Shown when this plan serves at least as " +
    "many stops; extra stops served and vans saved are counted too." +
    (rates.length ? ` ₹ at ${rates.join(" and ")}.` : "")
  );
}

/** Load as a 0..100 bar width (over-capacity is shown full). */
export function loadPercent(load: number, capacity: number): number {
  if (capacity <= 0) return load > 0 ? 100 : 0;
  return Math.min(100, Math.max(0, (100 * load) / capacity));
}

/** A route with its number (R1…, in the order the API returns them). */
export type NumberedRoute = { n: number; route: PlanRoute };

export const ROUTE_SORTS = {
  number: "Route",
  stops: "Stops",
  km: "Distance",
  time: "Time",
  load: "Load",
} as const;
export type RouteSort = keyof typeof ROUTE_SORTS;

export function numberRoutes(routes: PlanRoute[]): NumberedRoute[] {
  return routes.map((route, i) => ({ n: i + 1, route }));
}

/** Route number ascending; everything else descending (biggest first), ties by number. */
export function sortRoutes(routes: NumberedRoute[], by: RouteSort): NumberedRoute[] {
  const key = (r: NumberedRoute): number => {
    switch (by) {
      case "stops":
        return r.route.stops.length;
      case "km":
        return r.route.plannedDistanceM;
      case "time":
        return r.route.plannedDurationS;
      case "load":
        return loadPercent(r.route.load, r.route.capacity);
      default:
        return -r.n;
    }
  };
  return [...routes].sort((a, b) => key(b) - key(a) || a.n - b.n);
}

/** High-level warnings first, otherwise as the API sent them. */
export function sortWarnings(warnings: PlanWarning[]): PlanWarning[] {
  const rank = (w: PlanWarning) => (w.level === "high" ? 0 : 1);
  return warnings.map((w, i) => ({ w, i })).sort((a, b) => rank(a.w) - rank(b.w) || a.i - b.i).map((x) => x.w);
}

export const UNSERVED_REASONS: Record<UnservedReason, string> = {
  no_location: "No location",
  too_large: "Too large for any van",
  outside_shifts: "Time window outside van shifts",
  no_room: "No room on any route",
  removed: "Taken off its route",
};

const STAGES: Record<string, string> = {
  matrix: "Getting road distances",
  solving: "Optimizing routes",
  checking: "Checking routes",
  paths: "Drawing routes",
  saving: "Saving",
};

export function jobLabel(job: Pick<Job, "status" | "stage">): string {
  if (job.status === "queued") return "Waiting for a worker";
  if (job.status === "failed") return "Optimization failed";
  if (job.status === "done") return "Done";
  return (job.stage && STAGES[job.stage]) || "Starting";
}

export function isActive(job: Pick<Job, "status"> | null | undefined): boolean {
  return !!job && (job.status === "queued" || job.status === "running");
}

// ---------------------------------------------------------------- timeline

export type Axis = { start: number; end: number; hours: number[] };

const HOUR = 3600;

/** Whole hours covering every route and the selected route's windows (08:00–20:00 if empty). */
export function timelineAxis(routes: PlanRoute[], extra: number[] = []): Axis {
  const times = [...extra];
  for (const r of routes) {
    if (r.plannedStartS !== null) times.push(r.plannedStartS);
    if (r.plannedEndS !== null) times.push(r.plannedEndS);
  }
  let start = times.length ? Math.floor(Math.min(...times) / HOUR) * HOUR : 8 * HOUR;
  let end = times.length ? Math.ceil(Math.max(...times) / HOUR) * HOUR : 20 * HOUR;
  if (end - start < 2 * HOUR) end = start + 2 * HOUR;
  start = Math.max(0, start);
  end = Math.min(24 * HOUR, end);
  // Labels every hour, or every 2 hours on long days.
  const step = end - start > 12 * HOUR ? 2 * HOUR : HOUR;
  end = Math.min(24 * HOUR, start + Math.ceil((end - start) / step) * step); // end on a label
  const hours: number[] = [];
  for (let t = start; t <= end; t += step) hours.push(t);
  return { start, end, hours };
}

/** Seconds since midnight -> % across the axis (clamped). */
export function axisPercent(axis: Axis, seconds: number): number {
  const p = (100 * (seconds - axis.start)) / (axis.end - axis.start);
  return Math.min(100, Math.max(0, p));
}

/** Seconds since midnight in India for `now`. */
export function secondsIST(now = new Date()): number {
  const parts = new Intl.DateTimeFormat("en-GB", {
    timeZone: "Asia/Kolkata",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hourCycle: "h23",
  }).formatToParts(now);
  const get = (t: string) => Number(parts.find((p) => p.type === t)?.value ?? 0);
  return get("hour") * HOUR + get("minute") * 60 + get("second");
}

/** The selected route's time windows, merged where they overlap, for the timeline brackets. */
export function windowBrackets(route: PlanRoute | null): [number, number][] {
  if (!route) return [];
  const spans = route.stops
    .filter((s) => s.timeWindowStartS !== null && s.timeWindowEndS !== null)
    .map((s) => [s.timeWindowStartS, s.timeWindowEndS] as [number, number])
    .sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  const out: [number, number][] = [];
  for (const [a, b] of spans) {
    const last = out[out.length - 1];
    if (last && a <= last[1]) last[1] = Math.max(last[1], b);
    else out.push([a, b]);
  }
  return out;
}

// --- Driver progress on a published plan (#71) ----------------------------------------------

export const FAILURE_REASON_LABELS: Record<FailureReason, string> = {
  customer_not_available: "Customer not available",
  address_not_found: "Address not found",
  refused: "Customer refused",
  other: "Other reason",
};

export type RouteProgress = {
  state: "not_started" | "on_the_road" | "done";
  label: "Not started" | "On the road" | "Done";
  done: number;
  total: number;
  /** "2 of 19 done" (failed and skipped stops count as done). */
  text: string;
  /** The route ended before the driver got to these (#60): "3 not attempted", or null. */
  notAttempted: string | null;
};

export function routeProgress(
  route: Pick<PlanRoute, "status" | "done" | "stops"> & Partial<Pick<PlanRoute, "notAttempted">>,
): RouteProgress {
  const total = route.stops.length;
  const done = route.done;
  const left = route.notAttempted ?? 0;
  const finished = route.status === "completed" || (route.status === "in_progress" && total > 0 && done >= total);
  const state = finished ? "done" : route.status === "in_progress" ? "on_the_road" : "not_started";
  const label = state === "done" ? "Done" : state === "on_the_road" ? "On the road" : "Not started";
  return {
    state,
    label,
    done,
    total,
    text: `${done} of ${total} done`,
    notAttempted: left > 0 ? `${left} not attempted` : null,
  };
}

/** "14:05" in India time, for a completed stop. */
export function timeIST(iso: string): string {
  return new Intl.DateTimeFormat("en-GB", {
    timeZone: "Asia/Kolkata",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).format(new Date(iso));
}

export type StopOutcome = {
  kind: "delivered" | "failed" | "skipped" | "not_attempted";
  /** "Delivered", "Failed", "Skipped", "Not attempted" (#60: the route ended first). */
  label: string;
  /** "Customer refused" (failed only). */
  reason: string | null;
  /** "14:05" (India time), when it was recorded. */
  time: string | null;
  syncedLate: boolean;
  /** The driver's delivery photo, opened through /api/pod-photo/{stopId} (#16). */
  photoUrl: string | null;
  /** The photo was deleted after the org's retention period (no link then). */
  photoDeleted: boolean;
  /** The customer's delivery code (#16), deliveries only. "unverified" needs a dispatcher's eye. */
  code: { kind: CodeStatus; label: string; title: string } | null;
  /** Cash recorded on a delivery: "Cash ₹450 of ₹499" (`differs`) or "Cash ₹499". */
  cash: { label: string; differs: boolean; title: string } | null;
  /** The driver's note on a failed delivery. */
  note: string | null;
};

const CODE_LABELS: Record<CodeStatus, { label: string; title: string }> = {
  verified: { label: "Code verified", title: "The customer gave the driver the right delivery code" },
  unverified: {
    label: "Code not verified",
    title: "The customer's code was sent but not matched (wrong, not given, or too many wrong tries)",
  },
  not_sent: { label: "No code", title: "No delivery code reached this customer (no phone number, or the SMS failed)" },
};

function cashOutcome(due: number, collected: number | null): StopOutcome["cash"] {
  if (collected === null || (due === 0 && collected === 0)) return null;
  if (collected === due) {
    return { label: `Cash ${formatRupees(collected)}`, differs: false, title: `Collected ${formatRupees(collected)}, as due` };
  }
  return {
    label: `Cash ${formatRupees(collected)} of ${formatRupees(due)}`,
    differs: true,
    title: `Collected ${formatRupees(collected)}; ${formatRupees(due)} was due`,
  };
}

const OUTCOME_LABELS: Record<StopOutcome["kind"], string> = {
  delivered: "Delivered",
  failed: "Failed",
  skipped: "Skipped",
  not_attempted: "Not attempted",
};

/** What happened at a stop, or null while it's still to do. */
export function stopOutcome(
  stop: Pick<RouteStop, "id" | "status" | "completedAt" | "failureReason" | "syncedLate" | "hasPhoto"> &
    Partial<Pick<RouteStop, "codeStatus" | "photoDeleted" | "codAmountPaise" | "codCollectedPaise" | "note">>,
): StopOutcome | null {
  if (stop.status === "pending" || stop.status === "arrived") return null;
  const label = OUTCOME_LABELS[stop.status];
  return {
    kind: stop.status,
    label,
    reason: stop.status === "failed" && stop.failureReason ? FAILURE_REASON_LABELS[stop.failureReason] : null,
    time: stop.completedAt ? timeIST(stop.completedAt) : null,
    syncedLate: stop.syncedLate,
    photoUrl: stop.hasPhoto ? `/api/pod-photo/${stop.id}` : null,
    photoDeleted: Boolean(stop.photoDeleted) && !stop.hasPhoto,
    cash: stop.status === "delivered" ? cashOutcome(stop.codAmountPaise ?? 0, stop.codCollectedPaise ?? null) : null,
    note: stop.status === "failed" ? (stop.note ?? null) : null,
    code: stop.status === "delivered" && stop.codeStatus ? { kind: stop.codeStatus, ...CODE_LABELS[stop.codeStatus] } : null,
  };
}

/**
 * The plan with the drivers' latest progress (#17, polled from /progress) on top. Only for the
 * same plan and version: anything else means the plan itself changed, and it's reloaded instead.
 */
export function withProgress(plan: PlanDetail | null, progress: PlanProgress | null): PlanDetail | null {
  if (!plan || !progress || progress.planId !== plan.id || progress.version !== plan.version) return plan;
  const routes = new Map(progress.routes.map((r) => [r.id, r]));
  return {
    ...plan,
    started: progress.started,
    routesDetail: plan.routesDetail.map((r) => {
      const p = routes.get(r.id);
      if (!p) return r;
      const stops = new Map(p.stops.map((s) => [s.id, s]));
      return {
        ...r,
        status: p.status,
        startedAt: p.startedAt,
        completedAt: p.completedAt,
        done: p.done,
        notAttempted: p.notAttempted,
        stops: r.stops.map((s) => {
          const sp = stops.get(s.id);
          return sp ? { ...s, ...sp } : s;
        }),
      };
    }),
  };
}

/**
 * The badge on a map marker for these stops (one, or several grouped as "3–5"): failed if any
 * failed (that's what a dispatcher must see), delivered if all were delivered, else none.
 */
export function pinStatus(statuses: (RouteStop["status"] | undefined)[]): "delivered" | "failed" | null {
  if (statuses.some((x) => x === "failed")) return "failed";
  if (statuses.length && statuses.every((x) => x === "delivered")) return "delivered";
  return null;
}

/**
 * The plan the Route Planner opens: the one in the URL, else the newest for the depot and
 * date (`plans` newest first) that isn't a demo practice plan (#20: the demo opens on its live
 * plan, whose note links to the practice one), else the newest.
 */
export function choosePlan<P extends { id: string; demoKind: string | null }>(
  plans: P[],
  wanted?: string,
): P | null {
  return (
    (wanted ? plans.find((p) => p.id === wanted) : undefined) ??
    plans.find((p) => p.demoKind !== "practice") ??
    plans[0] ??
    null
  );
}
