import type { PlanRoute, RouteStop } from "@routewise/shared";
import { describe, expect, it } from "vitest";

import {
  choosePlan,
  approxRupees,
  axisPercent,
  formatDuration,
  formatKm,
  jobLabel,
  loadPercent,
  numberRoutes,
  savingsExplainer,
  savingsText,
  secondsIST,
  sortRoutes,
  sortWarnings,
  timelineAxis,
  windowBrackets,
} from "@/lib/planner";
import { decodePolyline } from "@/lib/polyline";

const H = 3600;

function stop(i: number, window: [number, number] | null = null): RouteStop {
  return {
    id: `s${i}`,
    sequence: i,
    orderId: `o${i}`,
    externalRef: `R-${i}`,
    customerName: null,
    area: "Saket",
    location: { lat: 28.5, lng: 77.2 },
    plannedArrivalS: 9 * H + i * 600,
    plannedDepartureS: 9 * H + i * 600 + 300,
    timeWindowStartS: window?.[0] ?? null,
    timeWindowEndS: window?.[1] ?? null,
    demand: 1,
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

function route(id: string, over: Partial<PlanRoute> = {}): PlanRoute {
  return {
    id,
    vehicle: { id: `v-${id}`, registrationNumber: `DL-${id}`, vehicleType: null },
    capacity: 100,
    driver: null,
    path: null,
    pathSource: "osrm",
    plannedDistanceM: 10_000,
    plannedDurationS: 2 * H,
    plannedStartS: 9 * H,
    plannedEndS: 11 * H,
    load: 50,
    stops: [stop(1), stop(2)],
    shiftEndS: 19 * H,
    overCapacity: 0,
    overShiftS: 0,
    locked: false,
    status: "planned",
    startedAt: null,
    completedAt: null,
    done: 0,
    notAttempted: 0,
    ...over,
  };
}

describe("formatting", () => {
  it("km and durations", () => {
    expect(formatKm(642_300)).toBe("642 km");
    expect(formatKm(4230)).toBe("4.2 km");
    expect(formatKm(1_234_000)).toBe("1,234 km");
    expect(formatDuration(14_700)).toBe("4h 05m");
    expect(formatDuration(2700)).toBe("45m");
  });

  it("rough rupees", () => {
    expect(approxRupees(243_456)).toBe("₹2,400");
    expect(approxRupees(48_700)).toBe("₹490");
    expect(approxRupees(12_345_678)).toBe("₹1,23,500");
  });
});

describe("savingsText", () => {
  const savings = {
    baselineDistanceM: 1_000_000,
    distanceM: 340_000,
    percent: 34.2,
    rupeesPaise: 272_000,
    extraStops: 0,
    vansSaved: 0,
  };

  it("shows % and ₹", () => {
    expect(savingsText({ savings })).toBe("34% fewer km · ≈ ₹2,700 saved");
  });

  it("adds extra stops served and vans saved when the plan did better", () => {
    expect(savingsText({ savings: { ...savings, extraStops: 2, vansSaved: 1 } })).toBe(
      "34% fewer km · ≈ ₹2,700 saved · +2 stops served · 1 van fewer",
    );
    expect(savingsText({ savings: { ...savings, extraStops: 1, vansSaved: 2 } })).toBe(
      "34% fewer km · ≈ ₹2,700 saved · +1 stop served · 2 vans fewer",
    );
  });

  it("with more km (it served more stops), shows only the gains", () => {
    const more = { ...savings, distanceM: -12_000, percent: -1.2, rupeesPaise: -9_600, extraStops: 3 };
    expect(savingsText({ savings: more })).toBe("+3 stops served");
    expect(savingsText({ savings: { ...more, vansSaved: -1 } })).toBe("+3 stops served");
  });

  it("is hidden when there's no fair baseline, or nothing gained", () => {
    expect(savingsText({ savings: null })).toBeNull();
    expect(savingsText({ savings: { ...savings, distanceM: -5, percent: -0.1 } })).toBeNull();
  });

  it("keeps a decimal under 1%, and leaves out ₹ when the cost per km is 0", () => {
    expect(savingsText({ savings: { ...savings, percent: 0.4, rupeesPaise: 0 } })).toBe("0.4% fewer km");
  });

  it("explains the comparison", () => {
    expect(savingsExplainer(800, 180_000)).toMatch(
      /nearest-neighbour.*at least as many stops.*₹8 per km and ₹1,800 per van-day\.$/,
    );
    expect(savingsExplainer(800, 0)).toMatch(/₹8 per km\.$/);
    expect(savingsExplainer(0, 0)).not.toContain("₹");
  });
});

describe("routes", () => {
  it("load bars clamp", () => {
    expect(loadPercent(50, 200)).toBe(25);
    expect(loadPercent(250, 200)).toBe(100);
    expect(loadPercent(0, 0)).toBe(0);
  });

  it("sorts by number ascending and the rest descending, ties by number", () => {
    const rs = numberRoutes([
      route("a", { stops: [stop(1)], plannedDistanceM: 5000, load: 90 }),
      route("b", { stops: [stop(1), stop(2), stop(3)], plannedDistanceM: 9000, load: 10 }),
      route("c", { stops: [stop(1)], plannedDistanceM: 7000, load: 40 }),
    ]);
    expect(sortRoutes(rs, "number").map((r) => r.n)).toEqual([1, 2, 3]);
    expect(sortRoutes(rs, "stops").map((r) => r.n)).toEqual([2, 1, 3]);
    expect(sortRoutes(rs, "km").map((r) => r.n)).toEqual([2, 3, 1]);
    expect(sortRoutes(rs, "load").map((r) => r.n)).toEqual([1, 3, 2]);
  });

  it("puts high warnings first, keeping order otherwise", () => {
    const ws = sortWarnings([
      { code: "a", level: "info", message: "a" },
      { code: "b", level: "high", message: "b" },
      { code: "c", level: "info", message: "c" },
      { code: "d", level: "high", message: "d" },
    ]);
    expect(ws.map((w) => w.code)).toEqual(["b", "d", "a", "c"]);
  });

  it("labels job progress", () => {
    expect(jobLabel({ status: "queued", stage: null })).toBe("Waiting for a worker");
    expect(jobLabel({ status: "running", stage: "solving" })).toBe("Optimizing routes");
    expect(jobLabel({ status: "running", stage: "mystery" })).toBe("Starting");
  });
});

describe("timeline", () => {
  it("covers whole hours around the routes", () => {
    const axis = timelineAxis([route("a", { plannedStartS: 8 * H + 1800, plannedEndS: 13 * H + 60 })]);
    expect(axis).toMatchObject({ start: 8 * H, end: 14 * H });
    expect(axis.hours).toEqual([8, 9, 10, 11, 12, 13, 14].map((h) => h * H));
    expect(axisPercent(axis, 11 * H)).toBe(50);
    expect(axisPercent(axis, 2 * H)).toBe(0);
    expect(axisPercent(axis, 23 * H)).toBe(100);
  });

  it("labels every 2 hours on long days, and defaults when empty", () => {
    expect(timelineAxis([route("a", { plannedStartS: 6 * H, plannedEndS: 21 * H })]).hours).toHaveLength(9);
    expect(timelineAxis([])).toMatchObject({ start: 8 * H, end: 20 * H });
  });

  it("merges overlapping windows into brackets", () => {
    const r = route("a", {
      stops: [stop(1, [10 * H, 12 * H]), stop(2, [11 * H, 13 * H]), stop(3), stop(4, [15 * H, 16 * H])],
    });
    expect(windowBrackets(r)).toEqual([
      [10 * H, 13 * H],
      [15 * H, 16 * H],
    ]);
    expect(windowBrackets(null)).toEqual([]);
  });

  it("knows the time in India", () => {
    expect(secondsIST(new Date("2026-11-19T04:30:15Z"))).toBe(10 * H + 15);
  });
});

describe("decodePolyline", () => {
  it("matches the API's encoder (precision 6)", () => {
    // From api/app/plans/polyline.encode.
    const pts = decodePolyline("wktlu@o~mlrC_cxC~c_D~plH~fcJvwtzuBo|dnlC");
    expect(pts).toEqual([
      [28.5355, 77.291],
      [28.6139, 77.209],
      [28.4595, 77.0266],
      [-33.86, 151.2],
    ]);
    expect(decodePolyline("")).toEqual([]);
    expect(() => decodePolyline("wktlu@")).toThrow(RangeError);
  });
});

describe("choosePlan (#20)", () => {
  const live = { id: "live", demoKind: "live" };
  const practice = { id: "practice", demoKind: "practice" };
  const plain = { id: "plain", demoKind: null };

  it("opens the plan in the URL, else the newest that isn't a practice plan", () => {
    expect(choosePlan([practice, live], "practice")).toBe(practice);
    expect(choosePlan([practice, live])).toBe(live);
    expect(choosePlan([plain, live])).toBe(plain);
  });

  it("falls back to a practice plan, or none", () => {
    expect(choosePlan([practice])).toBe(practice);
    expect(choosePlan([practice], "gone")).toBe(practice);
    expect(choosePlan([])).toBeNull();
  });
});
