import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

import { signInFresh } from "./helpers";

test("analytics shows the KPIs, charts and drivers, and filters through the URL (#19)", async ({ page }) => {
  await signInFresh(page);
  await page.goto("/analytics");
  await expect(page.getByRole("heading", { level: 1, name: "Analytics" })).toBeVisible();

  const onTime = page.getByRole("region", { name: "On time", exact: true });
  await expect(onTime).toContainText("96%"); // 24 of 25 a day
  await expect(page.getByRole("region", { name: "Km saved", exact: true })).toContainText("33%");
  await expect(page.getByRole("region", { name: "Deliveries", exact: true })).toContainText("2.5% failed");

  // Hovering the km chart shows that day's numbers.
  const chart = page.getByRole("img", { name: /Km planned vs actual/ });
  const box = (await chart.boundingBox())!;
  await page.mouse.move(box.x + box.width - 20, box.y + box.height / 2);
  await expect(page.getByRole("status").filter({ hasText: "Actual" })).toBeVisible();

  const drivers = page.getByRole("region", { name: "By driver" });
  await expect(drivers.getByRole("row", { name: /Suresh Yadav/ })).toContainText("+3%");

  const axe = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
  expect(axe.violations.map((v) => `${v.id}: ${v.help} (${v.nodes.length})`)).toEqual([]);

  // A driver filter: km saved is per plan, so it's not shown.
  await page.getByRole("combobox", { name: "Filter by driver" }).click();
  await page.getByRole("option", { name: "Imran Khan" }).click();
  await expect(page).toHaveURL(/driver=[0-9a-f-]{36}/);
  await expect(page.getByRole("region", { name: "Km saved", exact: true })).toContainText("clear the driver and vehicle filters");

  await page.getByRole("combobox", { name: "Date range" }).click();
  await page.getByRole("option", { name: "Last 7 days" }).click();
  await expect(page).toHaveURL(/range=7/);
});

test("analytics exports the days as CSV", async ({ page }) => {
  await signInFresh(page);
  await page.goto("/analytics?range=7");
  const download = page.waitForEvent("download");
  await page.getByRole("link", { name: "Export CSV" }).first().click();
  const file = await download;
  expect(file.suggestedFilename()).toMatch(/^routewise-daily-\d{4}-\d{2}-\d{2}-to-\d{4}-\d{2}-\d{2}\.csv$/);
  const text = await (await file.createReadStream()).toArray();
  const lines = Buffer.concat(text).toString("utf8").trim().split("\r\n");
  expect(lines[0].startsWith("date,routes,planned_km")).toBe(true);
  expect(lines).toHaveLength(8);
});
