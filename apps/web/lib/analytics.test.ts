import type { Analytics, AnalyticsCounts, AnalyticsDay } from "@routewise/shared";
import { describe, expect, it } from "vitest";

import {
  actualSeries,
  addDays,
  apiQuery,
  dailyCsv,
  deviation,
  driversCsv,
  failedPct,
  formatPct,
  km,
  onTimePct,
  onTimeSeries,
  parseRange,
  percentFloor,
  pct,
  plannedSeries,
  rangeEnding,
  rangeLabel,
  signedPct,
  todayIn,
  weeklySavings,
} from "./analytics";

const ZERO: AnalyticsCounts = {
  routes: 0,
  plannedDistanceM: 0,
  trackedRoutes: 0,
  trackedPlannedDistanceM: 0,
  actualDistanceM: 0,
  stops: 0,
  delivered: 0,
  failed: 0,
  notAttempted: 0,
  onTimeEligible: 0,
  onTime: 0,
};

function day(date: string, over: Partial<AnalyticsDay> = {}): AnalyticsDay {
  return {
    ...ZERO,
    date,
    savings: { plans: 0, baselineDistanceM: 0, distanceM: 0, rupeesPaise: 0, extraPlans: 0, extraStops: 0 },
    ...over,
  };
}

function saved(distanceM: number, baselineDistanceM: number) {
  return { plans: 1, baselineDistanceM, distanceM, rupeesPaise: 0, extraPlans: 0, extraStops: 0 };
}

describe("ranges and dates", () => {
  it("parses the range, defaulting to 30 days", () => {
    expect(parseRange("7")).toBe(7);
    expect(parseRange("90")).toBe(90);
    expect(parseRange("45")).toBe(30);
    expect(parseRange(undefined)).toBe(30);
  });

  it("counts calendar days back from today, inclusive", () => {
    expect(rangeEnding("2026-12-05", 7)).toEqual({
      start: "2026-11-29",
      end: "2026-12-05",
    });
    expect(addDays("2026-03-01", -1)).toBe("2026-02-28");
    expect(addDays("2026-12-31", 1)).toBe("2027-01-01");
  });

  it("finds today in the org's time zone", () => {
    const lateUtc = new Date("2026-12-05T20:00:00Z"); // 01:30 on the 6th in India
    expect(todayIn("Asia/Kolkata", lateUtc)).toBe("2026-12-06");
    expect(todayIn("UTC", lateUtc)).toBe("2026-12-05");
  });

  it("labels a range", () => {
    expect(rangeLabel("2026-11-06", "2026-12-05")).toBe("6 Nov – 5 Dec 2026");
    expect(rangeLabel("2026-12-28", "2027-01-03")).toBe("28 Dec 2026 – 3 Jan 2027");
  });
});

describe("metrics", () => {
  it("formats km and percentages", () => {
    expect(km(18_420_400)).toBe("18,420");
    expect(km(499)).toBe("0");
    expect(pct(1, 3)).toBe(33.3);
    expect(pct(1, 0)).toBeNull();
    expect(formatPct(94.1)).toBe("94.1%");
    expect(formatPct(null)).toBe("–");
    expect(signedPct(3.7)).toBe("+3.7%");
    expect(signedPct(-1.2)).toBe("−1.2%");
    expect(signedPct(0)).toBe("0%");
  });

  it("compares actual km with the planned km of the same (tracked) routes", () => {
    expect(
      deviation({
        trackedRoutes: 2,
        trackedPlannedDistanceM: 20_000,
        actualDistanceM: 20_740,
      }),
    ).toBe(3.7);
    expect(
      deviation({
        trackedRoutes: 1,
        trackedPlannedDistanceM: 10_000,
        actualDistanceM: 9_000,
      }),
    ).toBe(-10);
    expect(
      deviation({
        trackedRoutes: 0,
        trackedPlannedDistanceM: 0,
        actualDistanceM: 0,
      }),
    ).toBeNull();
  });

  it("on time is over delivered stops with a window; failed over stops with an outcome", () => {
    expect(onTimePct({ onTime: 2, onTimeEligible: 3 })).toBe(66.7);
    expect(onTimePct({ onTime: 0, onTimeEligible: 0 })).toBeNull();
    expect(failedPct({ delivered: 39, failed: 1 })).toBe(2.5);
    expect(failedPct({ delivered: 0, failed: 0 })).toBeNull();
  });
});

describe("series", () => {
  const daily = [
    day("2026-11-01", {
      routes: 2,
      trackedRoutes: 1,
      trackedPlannedDistanceM: 20_000,
      actualDistanceM: 21_000,
      onTime: 9,
      onTimeEligible: 10,
    }),
    day("2026-11-02"),
  ];

  it("leaves gaps (null) on days with nothing to show, not zeros", () => {
    expect(plannedSeries(daily)).toEqual([
      { date: "2026-11-01", value: 20 },
      { date: "2026-11-02", value: null },
    ]);
    expect(actualSeries(daily).map((p) => p.value)).toEqual([21, null]);
    expect(onTimeSeries(daily).map((p) => p.value)).toEqual([90, null]);
  });

  it("sums km saved per week, counting back from the last day", () => {
    const days = Array.from({ length: 10 }, (_, i) => day(addDays("2026-11-01", i)));
    days[0].savings = saved(1_000, 10_000); // in the short first block (3 days)
    days[5].savings = saved(2_000, 10_000);
    days[9].savings = saved(4_000, 10_000);
    const weeks = weeklySavings(days);
    expect(weeks.map((w) => [w.start, w.end, w.savedM, w.percent])).toEqual([
      ["2026-11-01", "2026-11-03", 1_000, 10],
      ["2026-11-04", "2026-11-10", 6_000, 30],
    ]);
    expect(weeks[1].label).toBe("4 Nov");
  });

  it("a week without plans has no percentage", () => {
    expect(weeklySavings([day("2026-11-01")])[0].percent).toBeNull();
    expect(weeklySavings([{ ...day("2026-11-01"), savings: null }])[0].savedM).toBe(0);
  });
});

describe("CSV export", () => {
  const a: Analytics = {
    start: "2026-11-01",
    end: "2026-11-01",
    timezone: "Asia/Kolkata",
    totals: ZERO,
    savings: null,
    failureReasons: [],
    daily: [
      day("2026-11-01", {
        routes: 1,
        plannedDistanceM: 20_500,
        trackedRoutes: 1,
        trackedPlannedDistanceM: 20_500,
        actualDistanceM: 21_000,
        stops: 3,
        delivered: 2,
        failed: 1,
        onTimeEligible: 2,
        onTime: 1,
        savings: saved(5_000, 25_500),
      }),
    ],
    drivers: [
      { ...ZERO, driver: { id: "d1", name: 'Ravi "R" Kumar' }, routes: 1 },
      { ...ZERO, driver: { id: "d2", name: "=HYPERLINK(1)" } },
      { ...ZERO, driver: null },
    ],
  };

  it("has a row per day with km, outcomes and savings", () => {
    const [head, row, end] = dailyCsv(a).split("\r\n");
    expect(head.split(",")).toEqual([
      "date",
      "routes",
      "planned_km",
      "tracked_routes",
      "tracked_planned_km",
      "actual_km",
      "actual_vs_planned_pct",
      "stops",
      "delivered",
      "failed",
      "not_attempted",
      "on_time_eligible",
      "on_time",
      "on_time_pct",
      "baseline_km",
      "km_saved",
      "km_saved_pct",
      "extra_stops_served",
    ]);
    expect(row).toBe("2026-11-01,1,20.5,1,20.5,21,2.4,3,2,1,0,2,1,50,25.5,5,19.6,0");
    expect(end).toBe("");
  });

  it("has a row per driver, quoting names and neutralising formulas", () => {
    const lines = driversCsv(a).trim().split("\r\n");
    expect(lines[1].startsWith('"Ravi ""R"" Kumar",1,0,0,0,,')).toBe(true);
    expect(lines[2].startsWith("'=HYPERLINK(1),")).toBe(true);
    expect(lines[3].startsWith("No driver,")).toBe(true);
  });
});

describe("apiQuery", () => {
  const id = "0b3c2f4e-1a2b-4c3d-8e9f-001122334455";
  it("maps the page's filters to the API's, dropping malformed ones", () => {
    expect(
      apiQuery({
        start: "2026-11-01",
        end: "2026-11-30",
        depot: id,
        driver: "x",
        vehicle: null,
      }),
    ).toBe(`?start=2026-11-01&end=2026-11-30&depotId=${id}`);
    expect(apiQuery({ start: "1; drop", end: "2026-11-30", driver: id })).toBe(`?end=2026-11-30&driverId=${id}`);
  });
});

describe("percentFloor", () => {
  it("starts a percentage axis ten points below the lowest value, in tens", () => {
    const pts = (...v: (number | null)[]) => v.map((value, i) => ({ date: `2026-11-0${i + 1}`, value }));
    expect(percentFloor(pts(96, 96, null))).toBe(80);
    expect(percentFloor(pts(91.5, 99))).toBe(80);
    expect(percentFloor(pts(5))).toBe(0);
    expect(percentFloor(pts(null))).toBe(0);
  });
});
