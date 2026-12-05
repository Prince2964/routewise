import type { LivePosition, PlanRoute, RouteStop } from "@routewise/shared";
import { describe, expect, it } from "vitest";

import { alertTitle, computeAlerts, distanceM, istTime } from "./alerts";
import { numberRoutes } from "./planner";

const DATE = "2026-12-05";
// 15:00 IST
const NOW = Date.parse("2026-12-05T15:00:00+05:30");
const DEPOT = { lat: 28.53, lng: 77.27 };
const min = (m: number) => m * 60_000;

function stop(i: number, over: Partial<RouteStop> = {}): RouteStop {
  return {
    id: `s-${i}`,
    externalRef: `AWB${i}`,
    location: { lat: 28.5 + i / 100, lng: 77.2 },
    status: "pending",
    timeWindowStartS: null,
    timeWindowEndS: null,
    ...over,
  } as RouteStop;
}

function route(over: Partial<PlanRoute> = {}): PlanRoute {
  return {
    id: "r-1",
    vehicle: { id: "v-1", registrationNumber: "DL-1LA-4501", vehicleType: null },
    driver: { id: "d-1", name: "Suresh Yadav" },
    status: "in_progress",
    startedAt: new Date(NOW - min(120)).toISOString(),
    stops: [stop(1), stop(2)],
    ...over,
  } as PlanRoute;
}

function pos(over: Partial<LivePosition> = {}): LivePosition {
  return {
    driverId: "d-1",
    routeId: "r-1",
    vehicleId: "v-1",
    time: new Date(NOW - 30_000).toISOString(),
    location: { lat: 28.6, lng: 77.1 }, // well away from the stops and the depot
    accuracyM: 10,
    speedMps: 0,
    headingDeg: null,
    batteryPct: 60,
    stillSince: new Date(NOW - min(2)).toISOString(),
    ...over,
  };
}

function alerts(r: PlanRoute, p: LivePosition | null, now = NOW) {
  return computeAlerts({ routes: numberRoutes([r]), positionOf: () => p, depot: DEPOT, date: DATE, now });
}

describe("no signal", () => {
  it("over 5 minutes since the last position, while the route is in progress", () => {
    expect(alerts(route(), pos({ time: new Date(NOW - min(5)).toISOString() }))).toEqual([]);
    const [a] = alerts(route(), pos({ time: new Date(NOW - min(5) - 1000).toISOString() }));
    expect(a).toMatchObject({ kind: "no_signal", routeId: "r-1", n: 1, vehicle: "DL-1LA-4501", driver: "Suresh Yadav" });
    expect(a.since).toBe(NOW - min(5) - 1000);
  });

  it("no position at all: counts from when the route started", () => {
    const [a] = alerts(route(), null);
    expect(a).toMatchObject({ kind: "no_signal", since: NOW - min(120) });
    expect(alertTitle(a, NOW)).toBe("No signal for 2 h 0 min");
  });

  it("clears on its own: a new position, or the route ends", () => {
    expect(alerts(route(), pos())).toEqual([]);
    expect(alerts(route({ status: "completed" }), null)).toEqual([]);
  });
});

describe("long idle", () => {
  const still = (m: number) => new Date(NOW - min(m)).toISOString();

  it("over 15 minutes in one place, away from its stops and the depot", () => {
    expect(alerts(route(), pos({ stillSince: still(15) }))).toEqual([]);
    const [a] = alerts(route(), pos({ stillSince: still(16) }));
    expect(a).toMatchObject({ kind: "long_idle", since: NOW - min(16) });
    expect(alertTitle(a, NOW)).toBe("Not moving for 16 min");
  });

  it("not at a stop (the driver may be waiting for the customer) or the depot", () => {
    const atStop = { lat: 28.51 + 0.001, lng: 77.2 }; // ~110 m from stop 1
    expect(alerts(route(), pos({ stillSince: still(40), location: atStop }))).toEqual([]);
    expect(alerts(route(), pos({ stillSince: still(40), location: DEPOT }))).toEqual([]);
  });

  it("a van with no signal is that, not idle; a new episode is a new alert", () => {
    const old = pos({ stillSince: still(40), time: new Date(NOW - min(10)).toISOString() });
    expect(alerts(route(), old).map((a) => a.kind)).toEqual(["no_signal"]);
    const [first] = alerts(route(), pos({ stillSince: still(20) }));
    const [second] = alerts(route(), pos({ stillSince: still(17) }));
    expect(first.id).not.toBe(second.id);
  });
});

describe("missed window", () => {
  it("a stop still to do whose window has closed", () => {
    const r = route({
      stops: [
        stop(1, { timeWindowEndS: 14 * 3600 }), // closed at 14:00
        stop(2, { timeWindowEndS: 14 * 3600, status: "delivered" }),
        stop(3, { timeWindowEndS: 16 * 3600 }), // still open
        stop(4, { timeWindowEndS: 14 * 3600, status: "arrived" }),
      ],
    });
    const found = alerts(r, pos()).filter((a) => a.kind === "missed_window");
    expect(found.map((a) => a.stopRef)).toEqual(["AWB1", "AWB4"]);
    expect(found[0].since).toBe(istTime(DATE, 14 * 3600));
    expect(alertTitle(found[0], NOW)).toBe("Window closed 1 h 0 min ago · AWB1");
  });

  it("also before the route starts; never once it has ended", () => {
    const stops = [stop(1, { timeWindowEndS: 14 * 3600 })];
    expect(alerts(route({ status: "planned", stops }), null).map((a) => a.kind)).toEqual(["missed_window"]);
    expect(alerts(route({ status: "completed", stops }), null)).toEqual([]);
  });
});

it("newest first", () => {
  const r = route({ stops: [stop(1, { timeWindowEndS: 10 * 3600 })] });
  expect(alerts(r, pos({ stillSince: new Date(NOW - min(20)).toISOString() })).map((a) => a.kind)).toEqual([
    "long_idle",
    "missed_window",
  ]);
});

it("distanceM", () => {
  expect(Math.round(distanceM({ lat: 28.5, lng: 77.2 }, { lat: 28.501, lng: 77.2 }))).toBe(111);
});
