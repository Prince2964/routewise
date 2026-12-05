import type { PlanRoute, RouteStop } from "@routewise/shared";
import { describe, expect, it } from "vitest";

import { BUCKET_MS, computeKpis, sparkPath } from "./kpis";

const DATE = "2026-12-05";
const ist = (hhmm: string) => Date.parse(`${DATE}T${hhmm}:00+05:30`);
const iso = (hhmm: string) => new Date(ist(hhmm)).toISOString();
const H = 3600;

function stop(over: Partial<RouteStop> = {}): RouteStop {
  return {
    id: Math.random().toString(36),
    status: "pending",
    arrivedAt: null,
    completedAt: null,
    timeWindowEndS: null,
    codAmountPaise: 0,
    codCollectedPaise: null,
    ...over,
  } as RouteStop;
}

function route(stops: RouteStop[], over: Partial<PlanRoute> = {}): PlanRoute {
  return { id: "r", status: "planned", startedAt: null, completedAt: null, stops, ...over } as PlanRoute;
}

const ROUTES = [
  route(
    [
      // Window ends 10:00: arrived 10:03 (within 5 min grace), delivered 10:10 -> on time.
      stop({ status: "delivered", arrivedAt: iso("10:03"), completedAt: iso("10:10"), timeWindowEndS: 10 * H, codAmountPaise: 50_000, codCollectedPaise: 50_000 }),
      // No "arrived": delivered 11:30 after a 11:00 window -> late.
      stop({ status: "delivered", completedAt: iso("11:30"), timeWindowEndS: 11 * H }),
      stop({ status: "failed", completedAt: iso("10:40"), timeWindowEndS: 9 * H, codAmountPaise: 20_000 }),
      stop({ codAmountPaise: 10_000 }),
    ],
    { status: "in_progress", startedAt: iso("09:00") },
  ),
  route(
    // No window: delivered, never counted for on time.
    [stop({ status: "delivered", completedAt: iso("09:50"), codCollectedPaise: 12_000 })],
    { status: "completed", startedAt: iso("09:30"), completedAt: iso("10:20") },
  ),
  route([stop()]), // not started
  route([]), // an empty route isn't a van
];

describe("computeKpis", () => {
  const k = computeKpis({ routes: ROUTES, date: DATE, now: ist("12:00"), graceMinutes: 5 });

  it("today's totals", () => {
    expect(k).toMatchObject({
      stops: 6,
      delivered: 3,
      failed: 1,
      onTimePct: 50,
      onTimeEligible: 2,
      vansOut: 1,
      vans: 3,
      cashPaise: 62_000,
      cashDuePaise: 80_000,
    });
  });

  it("grace counts: none, and the 10:03 arrival is late", () => {
    const strict = computeKpis({ routes: ROUTES, date: DATE, now: ist("12:00"), graceMinutes: 0 });
    expect(strict.onTimePct).toBe(0);
  });

  it("sparklines: 15-minute buckets from 06:00 to now, cumulative", () => {
    // 06:00 -> 12:00 is 24 buckets.
    expect(k.series.delivered).toHaveLength(24);
    const bucket = (hhmm: string) => Math.round((ist(hhmm) - ist("06:00")) / BUCKET_MS) - 1;
    expect(k.series.delivered[bucket("09:45")]).toBe(0);
    expect(k.series.delivered[bucket("10:00")]).toBe(1); // 09:50
    expect(k.series.delivered[bucket("12:00")]).toBe(3);
    expect(k.series.failed[bucket("10:45")]).toBe(1);
    // On time is a gap until a windowed stop is delivered.
    expect(k.series.onTimePct[bucket("10:00")]).toBeNull();
    expect(k.series.onTimePct[bucket("10:15")]).toBe(100);
    expect(k.series.onTimePct[bucket("11:30")]).toBe(50);
    // Vans out: R2 09:30-10:20, R1 from 09:00.
    expect(k.series.vansOut[bucket("09:00")]).toBe(1);
    expect(k.series.vansOut[bucket("10:15")]).toBe(2);
    expect(k.series.vansOut[bucket("10:30")]).toBe(1);
    expect(k.series.cashPaise[bucket("12:00")]).toBe(62_000);
  });

  it("a day with nothing yet", () => {
    const empty = computeKpis({ routes: [], date: DATE, now: ist("06:20"), graceMinutes: 5 });
    expect(empty).toMatchObject({ stops: 0, delivered: 0, onTimePct: null, vans: 0, cashPaise: 0 });
    expect(empty.series.delivered).toEqual([0, 0]);
  });
});

describe("sparkPath", () => {
  it("scales to the box, flat in the middle, gaps for null", () => {
    expect(sparkPath([0, 10], 10, 10)).toBe("M0.0 9.0L10.0 1.0");
    expect(sparkPath([3, 3], 10, 10)).toBe("M0.0 5.0L10.0 5.0");
    expect(sparkPath([1, null, 2], 10, 10)).toBe("M0.0 9.0M10.0 1.0");
    expect(sparkPath([null], 10, 10)).toBe("");
  });
});
