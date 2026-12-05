// Manual plan edits (#14): pure helpers for the planner (optimistic moves, labels, warnings).
import type {
  Lateness,
  PlanChange,
  PlanDetail,
  PlanRoute,
  RouteStop,
  UnservedOrder,
} from "@routewise/shared";

import { formatRupees } from "@/lib/format";
import { formatKm, type NumberedRoute } from "@/lib/planner";

/** Where an order is in the plan: on a route (with its position) or unserved. */
export type Place =
  | { kind: "route"; routeId: string; index: number; stop: RouteStop }
  | { kind: "unserved"; order: UnservedOrder };

export function findOrder(plan: PlanDetail, orderId: string): Place | null {
  for (const r of plan.routesDetail) {
    const index = r.stops.findIndex((s) => s.orderId === orderId);
    if (index >= 0) return { kind: "route", routeId: r.id, index, stop: r.stops[index] };
  }
  const order = plan.unservedOrders.find((u) => u.orderId === orderId);
  return order ? { kind: "unserved", order } : null;
}

/** A move: to a route at a position, or off its route (toRouteId null). */
export type Move = { orderId: string; toRouteId: string | null; toIndex: number };

/** True when the move would change nothing (same place, or already unserved). */
export function isNoop(plan: PlanDetail, move: Move): boolean {
  const from = findOrder(plan, move.orderId);
  if (!from) return true;
  if (move.toRouteId === null) return from.kind === "unserved";
  if (from.kind !== "route" || from.routeId !== move.toRouteId) return false;
  const len = plan.routesDetail.find((r) => r.id === move.toRouteId)?.stops.length ?? 0;
  return Math.min(move.toIndex, len - 1) === from.index;
}

function renumber(stops: RouteStop[]): RouteStop[] {
  return stops.map((s, i) => ({ ...s, sequence: i + 1 }));
}

function withLoad(route: PlanRoute, stops: RouteStop[]): PlanRoute {
  const load = stops.reduce((n, s) => n + s.demand, 0);
  return { ...route, stops, load, overCapacity: Math.max(0, load - route.capacity) };
}

/**
 * The plan as it will look after `move`, shown at once while the API recalculates. Stops keep
 * their old times until the API's answer replaces the whole plan.
 */
export function applyMove(plan: PlanDetail, move: Move): PlanDetail {
  const from = findOrder(plan, move.orderId);
  if (!from || isNoop(plan, move)) return plan;
  let routes = plan.routesDetail;
  let unserved = plan.unservedOrders;
  let stop: RouteStop;
  if (from.kind === "route") {
    stop = from.stop;
    routes = routes.map((r) =>
      r.id === from.routeId ? withLoad(r, renumber(r.stops.filter((s) => s.orderId !== move.orderId))) : r,
    );
  } else {
    const u = from.order;
    stop = {
      id: `pending-${u.orderId}`,
      sequence: 0,
      orderId: u.orderId,
      externalRef: u.externalRef,
      customerName: u.customerName,
      area: u.area,
      location: u.location,
      plannedArrivalS: null,
      plannedDepartureS: null,
      timeWindowStartS: null,
      timeWindowEndS: null,
      demand: 0,
      lateS: 0,
      lateness: null,
      status: "pending",
      arrivedAt: null,
      completedAt: null,
      failureReason: null,
      syncedLate: false,
      hasPhoto: false,
      codeStatus: null,
      photoDeleted: false,
      codAmountPaise: 0,
      codCollectedPaise: null,
      note: null,
    };
    unserved = unserved.filter((x) => x.orderId !== move.orderId);
  }
  if (move.toRouteId === null) {
    unserved = [
      ...unserved,
      {
        orderId: stop.orderId,
        externalRef: stop.externalRef,
        reason: "removed",
        customerName: stop.customerName,
        area: stop.area,
        location: stop.location,
      },
    ];
  } else {
    routes = routes.map((r) => {
      if (r.id !== move.toRouteId) return r;
      const stops = [...r.stops];
      stops.splice(Math.min(move.toIndex, stops.length), 0, stop);
      return withLoad(r, renumber(stops));
    });
  }
  const served = routes.reduce((n, r) => n + r.stops.length, 0);
  return { ...plan, routesDetail: routes, unservedOrders: unserved, served, unserved: unserved.length };
}

function nameOf(place: Place): string {
  if (place.kind === "route") return place.stop.customerName ?? place.stop.externalRef;
  return place.order.customerName ?? place.order.externalRef;
}

/** What a move did, for the toast: "Moved Priyanka Kapoor to R4". */
export function moveLabel(plan: PlanDetail, routes: NumberedRoute[], move: Move): string {
  const from = findOrder(plan, move.orderId);
  if (!from) return "Moved the stop";
  const name = nameOf(from);
  const n = (id: string) => routes.find((r) => r.route.id === id)?.n;
  if (move.toRouteId === null) {
    return from.kind === "route" ? `Took ${name} off R${n(from.routeId)}` : `Moved ${name}`;
  }
  if (from.kind === "unserved") return `Added ${name} to R${n(move.toRouteId)}`;
  if (from.routeId === move.toRouteId) return `Moved ${name} to stop ${move.toIndex + 1}`;
  return `Moved ${name} to R${n(move.toRouteId)}`;
}

/** "+3 min" (within the grace minutes) or "Late 25 min"; null when on time. */
export function lateText(stop: Pick<RouteStop, "lateS" | "lateness">): string | null {
  if (!stop.lateness || stop.lateS <= 0) return null;
  const min = Math.ceil(stop.lateS / 60);
  return stop.lateness === "grace" ? `+${min} min` : `Late ${min} min`;
}

export function isLate(lateness: Lateness | null): boolean {
  return lateness === "late";
}

/** A route's problems, for its row and the stops panel. */
export function routeProblems(route: PlanRoute): string[] {
  const out: string[] = [];
  if (route.overCapacity > 0) out.push(`Over capacity by ${route.overCapacity}`);
  if (route.overShiftS > 0) out.push(`Back ${Math.ceil(route.overShiftS / 60)} min after shift`);
  const late = route.stops.filter((s) => s.lateness === "late").length;
  if (late) out.push(`${late} late ${late === 1 ? "stop" : "stops"}`);
  return out;
}

/** "manual edits: +8 km (≈ ₹64)", or null when the edits haven't changed the km. */
export function manualEditsText(
  plan: Pick<PlanDetail, "manualEditsDistanceM" | "costPerKmPaise">,
): string | null {
  const m = plan.manualEditsDistanceM;
  if (m === null || Math.abs(m) < 50) return null;
  const km = formatKm(Math.abs(m));
  // Whole rupees: ₹8/km x 8 km = "₹64".
  const paise = Math.round((Math.abs(m) / 1000) * plan.costPerKmPaise / 100) * 100;
  const money = paise > 0 ? ` (${formatRupees(paise)})` : "";
  return `manual edits: ${m > 0 ? "+" : "−"}${km}${money}`;
}

const CHANGE: Record<PlanChange["kind"], string> = {
  edit: "Edited",
  undo: "Edited",
  optimize: "Optimized",
  publish: "Published",
  unpublish: "Unpublished",
  driver_change: "Driver changed",
};

/** "Edited by Amit Sharma · 14:32" (India time). */
export function changeText(change: PlanChange | null): string | null {
  if (!change) return null;
  const at = new Intl.DateTimeFormat("en-GB", {
    timeZone: "Asia/Kolkata",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  }).format(new Date(change.at));
  return `${CHANGE[change.kind]}${change.by ? ` by ${change.by.name}` : ""} · ${at}`;
}

/** Is any stop on the plan late beyond grace, or any route over capacity or its shift? */
export function hasViolations(plan: Pick<PlanDetail, "violations">): boolean {
  const v = plan.violations;
  return v.lateStops + v.overCapacityRoutes + v.overShiftRoutes > 0;
}

/** Can the dispatcher still change this route's driver? (Published: until it starts.) */
export function canChangeDriver(plan: Pick<PlanDetail, "status">): boolean {
  return plan.status === "ready" || plan.status === "published";
}
