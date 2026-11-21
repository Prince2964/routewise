import AxeBuilder from "@axe-core/playwright";
import { expect, type Page, test } from "@playwright/test";

import { signInFresh } from "./helpers";

// Plans come from e2e/mock-plans.mjs (see the dates there). Map tiles are blocked: the map
// falls back to a plain background and still draws the routes.
const READY = "2030-01-15";
const UNFAIR = "2030-01-17";

function draftDate(): string {
  const d = new Date(Date.UTC(2040, 0, 1) + Math.floor(Math.random() * 3650) * 86_400_000);
  return d.toISOString().slice(0, 10);
}

async function expectNoAxeViolations(page: Page) {
  const results = await new AxeBuilder({ page })
    .exclude("[data-testid=planner-map]") // the canvas; the list and timeline carry its content
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  expect(results.violations.map((v) => `${v.id}: ${v.help} (${v.nodes.length})`)).toEqual([]);
}

test.beforeEach(async ({ page }) => {
  await page.route("**/tiles.openfreemap.org/**", (r) => r.abort());
  await signInFresh(page);
});

test("a ready plan: summary with savings, warnings, routes, unserved and the timeline", async ({ page }) => {
  await page.goto(`/route-planner?date=${READY}`);
  await expect(page.getByRole("heading", { name: "Route Planner" })).toBeVisible();
  await expect(page.getByTestId("plan-status")).toHaveText("Ready");
  await expect(page.getByTestId("plan-savings")).toHaveText(
    "34% fewer km · ≈ ₹4,400 saved · +2 stops served · 1 van fewer",
  );
  await page.getByRole("button", { name: "How savings are calculated" }).hover();
  await expect(page.getByRole("tooltip")).toContainText("at least as many stops");
  await expect(page.getByRole("tooltip")).toContainText("₹8 per km and ₹1,800 per van-day");
  await page.mouse.move(0, 0);

  // High warnings first.
  const warnings = page.getByRole("list", { name: "Plan warnings" }).getByRole("listitem");
  await expect(warnings.first()).toHaveText("Approximate route lines (road data unavailable)");

  const rows = page.getByTestId("route-list").locator("[data-testid^=route-row-]");
  await expect(rows).toHaveCount(12);
  await expect(page.getByTestId("route-row-3")).toContainText("approx.");
  await expect(page.getByTestId("route-row-1")).toContainText("Venkataraghavan");
  await expect(page.getByTestId("plan-summary")).toContainText(/ · \d+h total · 12 vans/);

  // Sorting by stops puts the longest routes first (3 extra stops on R3, R6, R9, R12).
  await page.getByRole("combobox", { name: "Sort routes" }).click();
  await page.getByRole("option", { name: "By stops" }).click();
  await expect(rows.first()).toHaveAttribute("data-testid", "route-row-3");

  await page.getByTestId("unserved").getByText("Review").click();
  await expect(page.getByTestId("unserved")).toContainText("Meena Iyer");
  await expect(page.getByTestId("unserved")).toContainText("Time window outside van shifts");

  // Map and timeline.
  await expect(page.getByTestId("planner-map")).toHaveAttribute("data-routes-drawn", "12");
  await expect(page.getByTestId("timeline").getByRole("button")).toHaveCount(12);
  await expectNoAxeViolations(page);
});

test("selecting a route shows its stops, numbered on the map, with window brackets", async ({ page }) => {
  await page.goto(`/route-planner?date=${READY}`);
  await page.getByTestId("route-row-2").click();
  await expect(page).toHaveURL(/route=[0-9a-f-]{36}/);
  await expect(page.getByTestId("route-row-2")).toHaveAttribute("aria-pressed", "true");

  const panel = page.getByTestId("stops-panel");
  await expect(panel.getByRole("heading", { level: 2 })).toContainText("Suresh Yadav");
  await expect(panel.getByTestId("stop-list").getByRole("listitem")).toHaveCount(6);
  // Overlapping stops share a marker ("3–5"); together the markers cover every stop.
  await expect
    .poll(() =>
      page
        .getByTestId("stop-marker")
        .evaluateAll((els) => els.reduce((n, e) => n + Number(e.getAttribute("data-stops")), 0)),
    )
    .toBe(6);
  await expect(page.getByTestId("timeline-row-2")).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByTestId("window-bracket").first()).toBeVisible();
  await expectNoAxeViolations(page);

  // A reload keeps the selection (it's in the URL); closing clears it.
  await page.reload();
  await expect(page.getByTestId("stops-panel")).toBeVisible();
  await page.getByRole("button", { name: "Close route" }).click();
  await expect(page.getByTestId("stops-panel")).toHaveCount(0);
  await expect(page).not.toHaveURL(/route=/);
});

test("savings are hidden when the plan served fewer stops than the baseline", async ({ page }) => {
  await page.goto(`/route-planner?date=${UNFAIR}`);
  await expect(page.getByTestId("plan-summary")).toContainText("3 vans");
  await expect(page.getByTestId("plan-savings")).toHaveCount(0);
});

test("optimize a draft with live progress", async ({ page }) => {
  await page.goto(`/route-planner?date=${draftDate()}`);
  await expect(page.getByTestId("plan-status")).toHaveText("Draft");
  await expect(page.getByText("Not optimized yet")).toBeVisible();

  await page.getByRole("button", { name: "Optimize", exact: true }).click();
  await expect(page.getByRole("progressbar", { name: "Optimizing" })).toBeVisible();
  // The mock job takes 4 polls (1 s apart, plus the server action each time).
  await expect(page.getByTestId("optimize-done")).toContainText("Plan ready: 4 routes", { timeout: 20_000 });
  await expect(page.getByTestId("optimize-done")).toContainText("2 orders added");
  await expect(page.getByTestId("route-list").locator("[data-testid^=route-row-]")).toHaveCount(4);
  await expect(page.getByRole("button", { name: "Re-optimize" })).toBeEnabled();
});

test("no orders and no plan: points to the Orders page", async ({ page }) => {
  await page.goto("/route-planner?date=2031-03-03");
  await expect(page.getByText("No orders for this day")).toBeVisible();
  await expect(page.getByRole("button", { name: "Optimize", exact: true })).toBeDisabled();
  await expect(page.getByRole("link", { name: "Upload orders" })).toBeVisible();
});

test("phones get the route list only", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(`/route-planner?date=${READY}`);
  await expect(page.getByTestId("route-list").locator("[data-testid^=route-row-]")).toHaveCount(12);
  await expect(page.getByTestId("planner-map")).toHaveCount(0);
  await expect(page.getByTestId("timeline")).toHaveCount(0);
});

for (const width of [1280, 1366]) {
  test(`stop times are never cut off, and long names don't clip the header (${width}px)`, async ({ page }) => {
    await page.setViewportSize({ width, height: 768 });
    await page.goto(`/route-planner?date=${READY}`);
    await page.getByTestId("route-row-1").click();
    const panel = page.getByTestId("stops-panel");
    const heading = panel.getByRole("heading", { level: 2 });
    await expect(heading).toContainText("Venkataraghavan Subramaniam Iyer");
    // Wrapped, not truncated: nothing hidden in the header.
    for (const el of [heading, panel.getByText(/refrigerated/)]) {
      expect(await el.evaluate((e) => e.scrollWidth <= e.clientWidth)).toBe(true);
    }
    const stops = panel.getByTestId("stop");
    await expect(stops).toHaveCount(5);
    for (let i = 0; i < 5; i++) {
      const stop = stops.nth(i);
      const eta = stop.getByTestId("stop-eta");
      await expect(eta).toHaveText(/\d{2}:\d{2}$/);
      const [s, e] = [await stop.boundingBox(), await eta.boundingBox()];
      expect(e!.width).toBeGreaterThan(20);
      expect(e!.x + e!.width).toBeLessThanOrEqual(s!.x + s!.width);
    }
    // The long address is the part that gives way.
    const address = stops.first().getByText(/Institutional Area/);
    expect(await address.evaluate((e) => e.scrollWidth > e.clientWidth)).toBe(true);
  });
}
