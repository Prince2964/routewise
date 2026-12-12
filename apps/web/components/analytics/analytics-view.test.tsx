import type { Analytics, AnalyticsCounts, AnalyticsSavings } from "@routewise/shared";
import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { AnalyticsView } from "./analytics-view";

const counts: AnalyticsCounts = {
  routes: 4,
  plannedDistanceM: 300_000,
  trackedRoutes: 4,
  trackedPlannedDistanceM: 300_000,
  actualDistanceM: 290_000,
  stops: 40,
  delivered: 36,
  failed: 4,
  notAttempted: 0,
  onTimeEligible: 36,
  onTime: 36,
};

function data(savings: AnalyticsSavings): Analytics {
  return {
    start: "2026-12-13",
    end: "2026-12-13",
    timezone: "Asia/Kolkata",
    totals: counts,
    savings,
    daily: [{ ...counts, date: "2026-12-13", savings }],
    drivers: [],
    failureReasons: [],
  };
}

const NONE = { plans: 0, baselineDistanceM: 0, distanceM: 0, rupeesPaise: 0, extraPlans: 0, extraStops: 0 };

function tile() {
  return within(screen.getByRole("region", { name: "Km saved" }));
}

describe("AnalyticsView: km saved (like for like)", () => {
  it("shows extra stops, not a negative km figure, when only plans that served more count", async () => {
    render(<AnalyticsView data={data({ ...NONE, extraPlans: 1, extraStops: 22 })} exportBase="/x" />);
    expect(tile().getByText("–")).toBeTruthy();
    expect(tile().getByText(/nearest-neighbour couldn.t fit/).textContent).toContain("+22 stops");
    expect(screen.getByText(/Not in the km: 1 plan that served 22 more stops/)).toBeTruthy();
  });

  it("shows km and percent for comparable plans, with extra stops beside them", () => {
    render(
      <AnalyticsView
        data={data({ plans: 2, baselineDistanceM: 100_000, distanceM: 30_000, rupeesPaise: 0, extraPlans: 1, extraStops: 1 })}
        exportBase="/x"
      />,
    );
    expect(tile().getByText("30%")).toBeTruthy();
    expect(tile().getByText(/stop nearest-neighbour couldn.t fit/).textContent).toContain("+1 stop");
  });

  it("says when there is nothing to compare", () => {
    render(<AnalyticsView data={data(NONE)} exportBase="/x" />);
    expect(tile().getByText("no plans to compare yet")).toBeTruthy();
    expect(screen.queryByText(/Not in the km/)).toBeNull();
  });
});
