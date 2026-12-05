import type { PlanDetail, PlanRoute, RouteStop } from "@routewise/shared";
import { describe, expect, it } from "vitest";

import { numberRoutes } from "@/lib/planner";
import {
  applyMove,
  changeText,
  findOrder,
  hasViolations,
  isNoop,
  lateText,
  manualEditsText,
  moveLabel,
  routeProblems,
} from "@/lib/planner-edits";

const H = 3600;

function stop(id: string, demand = 2): RouteStop {
  return {
    id: `s-${id}`,
    sequence: 0,
    orderId: id,
    externalRef: `AWB-${id}`,
    customerName: `Customer ${id}`,
    area: "Saket",
    location: { lat: 28.5, lng: 77.2 },
    plannedArrivalS: 9 * H,
    plannedDepartureS: 9 * H + 300,
    timeWindowStartS: null,
    timeWindowEndS: null,
    demand,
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
}

function route(id: string, orders: string[], capacity = 10): PlanRoute {
  const stops = orders.map((o, i) => ({ ...stop(o), sequence: i + 1 }));
  return {
    id,
    vehicle: { id: `v-${id}`, registrationNumber: `DL-${id}`, vehicleType: null },
    capacity,
    driver: null,
    path: null,
    pathSource: "osrm",
    plannedDistanceM: 10_000,
    plannedDurationS: 2 * H,
    plannedStartS: 9 * H,
    plannedEndS: 11 * H,
    load: stops.reduce((n, s) => n + s.demand, 0),
    stops,
    shiftEndS: 19 * H,
    overCapacity: 0,
    overShiftS: 0,
    locked: false,
    status: "planned",
    startedAt: null,
    completedAt: null,
    done: 0,
    notAttempted: 0,
  };
}

function plan(): PlanDetail {
  return {
    routesDetail: [route("a", ["1", "2", "3"]), route("b", ["4"], 4)],
    unservedOrders: [
      { orderId: "9", externalRef: "AWB-9", reason: "no_room", customerName: "Meena Iyer", area: "Dwarka",
        location: null },
    ],
    served: 4,
    unserved: 1,
    manualEditsDistanceM: 0,
    costPerKmPaise: 800,
    violations: { lateStops: 0, graceStops: 0, overCapacityRoutes: 0, overShiftRoutes: 0 },
  } as unknown as PlanDetail;
}

const ids = (r: PlanRoute) => r.stops.map((s) => s.orderId);

describe("optimistic moves", () => {
  it("reorders within a route and renumbers", () => {
    const p = applyMove(plan(), { orderId: "1", toRouteId: "a", toIndex: 2 });
    expect(ids(p.routesDetail[0])).toEqual(["2", "3", "1"]);
    expect(p.routesDetail[0].stops.map((s) => s.sequence)).toEqual([1, 2, 3]);
  });

  it("moves to another route, updating loads and capacity", () => {
    const p = applyMove(plan(), { orderId: "2", toRouteId: "b", toIndex: 0 });
    expect(ids(p.routesDetail[0])).toEqual(["1", "3"]);
    expect(ids(p.routesDetail[1])).toEqual(["2", "4"]);
    expect(p.routesDetail[0].load).toBe(4);
    expect(p.routesDetail[1]).toMatchObject({ load: 4, overCapacity: 0 });
    const over = applyMove(p, { orderId: "3", toRouteId: "b", toIndex: 99 });
    expect(ids(over.routesDetail[1])).toEqual(["2", "4", "3"]);
    expect(over.routesDetail[1].overCapacity).toBe(2);
  });

  it("takes a stop off its route, and puts an unserved order on one", () => {
    const off = applyMove(plan(), { orderId: "4", toRouteId: null, toIndex: 0 });
    expect(off.routesDetail[1].stops).toEqual([]);
    expect(off.unservedOrders.map((u) => [u.orderId, u.reason])).toEqual([
      ["9", "no_room"],
      ["4", "removed"],
    ]);
    expect([off.served, off.unserved]).toEqual([3, 2]);
    const on = applyMove(plan(), { orderId: "9", toRouteId: "a", toIndex: 1 });
    expect(ids(on.routesDetail[0])).toEqual(["1", "9", "2", "3"]);
    expect(on.routesDetail[0].stops[1].plannedArrivalS).toBeNull(); // until the API answers
    expect(on.unservedOrders).toEqual([]);
  });

  it("knows no-ops", () => {
    expect(isNoop(plan(), { orderId: "1", toRouteId: "a", toIndex: 0 })).toBe(true);
    expect(isNoop(plan(), { orderId: "3", toRouteId: "a", toIndex: 99 })).toBe(true);
    expect(isNoop(plan(), { orderId: "9", toRouteId: null, toIndex: 0 })).toBe(true);
    expect(isNoop(plan(), { orderId: "1", toRouteId: "b", toIndex: 0 })).toBe(false);
    expect(applyMove(plan(), { orderId: "missing", toRouteId: "a", toIndex: 0 }).routesDetail[0].stops).toHaveLength(3);
  });

  it("finds orders", () => {
    expect(findOrder(plan(), "2")).toMatchObject({ kind: "route", routeId: "a", index: 1 });
    expect(findOrder(plan(), "9")).toMatchObject({ kind: "unserved" });
    expect(findOrder(plan(), "x")).toBeNull();
  });

  it("labels moves for the toast", () => {
    const p = plan();
    const routes = numberRoutes(p.routesDetail);
    expect(moveLabel(p, routes, { orderId: "2", toRouteId: "b", toIndex: 0 })).toBe("Moved Customer 2 to R2");
    expect(moveLabel(p, routes, { orderId: "1", toRouteId: "a", toIndex: 2 })).toBe("Moved Customer 1 to stop 3");
    expect(moveLabel(p, routes, { orderId: "4", toRouteId: null, toIndex: 0 })).toBe("Took Customer 4 off R2");
    expect(moveLabel(p, routes, { orderId: "9", toRouteId: "a", toIndex: 0 })).toBe("Added Meena Iyer to R1");
  });
});

describe("warnings", () => {
  it("lateness: a soft note within grace, a warning beyond", () => {
    expect(lateText({ lateS: 0, lateness: null })).toBeNull();
    expect(lateText({ lateS: 170, lateness: "grace" })).toBe("+3 min");
    expect(lateText({ lateS: 1500, lateness: "late" })).toBe("Late 25 min");
  });

  it("route problems", () => {
    const r = route("a", ["1", "2"]);
    expect(routeProblems(r)).toEqual([]);
    r.overCapacity = 4;
    r.overShiftS = 1500;
    r.stops[0] = { ...r.stops[0], lateS: 1800, lateness: "late" };
    r.stops[1] = { ...r.stops[1], lateS: 60, lateness: "grace" };
    expect(routeProblems(r)).toEqual(["Over capacity by 4", "Back 25 min after shift", "1 late stop"]);
  });

  it("has violations: late beyond grace, capacity or shift; grace alone doesn't count", () => {
    const p = plan();
    expect(hasViolations(p)).toBe(false);
    p.violations.graceStops = 3;
    expect(hasViolations(p)).toBe(false);
    p.violations.overCapacityRoutes = 1;
    expect(hasViolations(p)).toBe(true);
  });
});

describe("what edits cost, and who changed the plan", () => {
  it("manual edits in km and rupees", () => {
    expect(manualEditsText({ manualEditsDistanceM: null, costPerKmPaise: 800 })).toBeNull();
    expect(manualEditsText({ manualEditsDistanceM: 20, costPerKmPaise: 800 })).toBeNull();
    expect(manualEditsText({ manualEditsDistanceM: 8000, costPerKmPaise: 800 })).toBe("manual edits: +8.0 km (₹64)");
    expect(manualEditsText({ manualEditsDistanceM: -12_400, costPerKmPaise: 800 })).toBe(
      "manual edits: −12 km (₹99)",
    );
    expect(manualEditsText({ manualEditsDistanceM: 3000, costPerKmPaise: 0 })).toBe("manual edits: +3.0 km");
  });

  it("last change, in India time", () => {
    expect(changeText(null)).toBeNull();
    const by = { id: "u", name: "Amit Sharma" };
    expect(changeText({ kind: "edit", by, at: "2026-11-20T09:02:00Z" })).toBe("Edited by Amit Sharma · 14:32");
    expect(changeText({ kind: "publish", by, at: "2026-11-20T09:35:00Z" })).toBe(
      "Published by Amit Sharma · 15:05",
    );
    expect(changeText({ kind: "optimize", by: null, at: "2026-11-20T03:30:00Z" })).toBe("Optimized · 09:00");
  });
});
