import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import { ORG_NAME, signInFresh } from "./helpers";

const SECTIONS = [
  ["Live Ops", "/live-ops"],
  ["Orders", "/orders"],
  ["Route Planner", "/route-planner"],
  ["Vehicles", "/vehicles"],
  ["Drivers", "/drivers"],
  ["Analytics", "/analytics"],
  ["Settings", "/settings"],
] as const;

async function expectNoAxeViolations(page: Page) {
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  expect(results.violations.map((v) => `${v.id}: ${v.help} (${v.nodes.length})`)).toEqual([]);
}

test("the dock reaches every section and marks the current one", async ({ page }) => {
  await signInFresh(page);
  await expect(page.getByTestId("org-name")).toHaveText(ORG_NAME);
  const dock = page.getByRole("navigation", { name: "Main" });

  for (const [label, path] of SECTIONS) {
    await dock.getByRole("link", { name: label, exact: true }).click();
    await expect(page).toHaveURL(new RegExp(`${path}$`));
    await expect(page.getByRole("heading", { level: 1, name: label })).toBeVisible();
    await expect(page).toHaveTitle(`${label} · RouteWise`);
    await expect(dock.getByRole("link", { name: label, exact: true })).toHaveAttribute(
      "aria-current",
      "page",
    );
    await expect(page.getByTestId("org-name")).toHaveText(ORG_NAME);
  }
});

test("Login has no accessibility violations", async ({ page }) => {
  await page.goto("/login");
  await expectNoAxeViolations(page);
});

test("Login error state has no accessibility violations", async ({ page }) => {
  await page.goto("/login?error=driver_account");
  await expect(page.locator("form").getByRole("alert")).toBeVisible();
  await expectNoAxeViolations(page);
});

for (const path of ["/live-ops", "/orders"]) {
  test(`the shell on ${path} has no accessibility violations`, async ({ page }) => {
    await signInFresh(page);
    await page.goto(path);
    await expect(page.getByTestId("org-name")).toBeVisible();
    await expectNoAxeViolations(page);
  });
}

test.describe("phone width", () => {
  test.use({ viewport: { width: 390, height: 844 } });

  test("the dock becomes a slide-out menu", async ({ page }) => {
    await signInFresh(page);
    await page.getByRole("button", { name: "Open menu" }).click();
    const menu = page.getByRole("dialog");
    await expect(menu).toContainText(ORG_NAME);
    await menu.getByRole("link", { name: "Analytics" }).click();
    await expect(page).toHaveURL(/\/analytics$/);
    await expect(page.getByRole("heading", { level: 1, name: "Analytics" })).toBeVisible();
    await expectNoAxeViolations(page);
  });
});

test("the top-right org, depot and user names are never cut off", async ({ page }) => {
  await signInFresh(page);
  for (const path of ["/live-ops", "/route-planner?date=2030-01-15", "/orders"]) {
    for (const width of [1024, 1280, 1366, 1440]) {
      await page.setViewportSize({ width, height: 768 });
      await page.goto(path);
      const cluster = page.getByTestId("user-menu").locator("xpath=ancestor::div[contains(@class,'rounded-xl')][1]");
      await expect(cluster.getByText("Priya Sharma").last()).toBeVisible();
      const clipped = await cluster.evaluate((box) =>
        [...box.querySelectorAll("*")]
          .filter((e) => !e.classList.contains("sr-only") && e.children.length === 0)
          .filter((e) => e.textContent?.trim() && e.scrollWidth > e.clientWidth + 1)
          .map((e) => e.textContent!.trim()),
      );
      expect(clipped, `${path} at ${width}px`).toEqual([]);
    }
  }
});
