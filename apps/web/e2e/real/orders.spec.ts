// Against the real API and worker: upload the Delhi NCR sample, fix a row, skip a row,
// import, and see the orders. CI runs the worker with GEOCODER=fake (no external calls).
import path from "node:path";

import { expect, test } from "@playwright/test";

const EMAIL = process.env.E2E_EMAIL;
const PASSWORD = process.env.E2E_PASSWORD;
const SAMPLE = path.resolve(__dirname, "../../../../api/tests/fixtures/orders_delhi_ncr.csv");

test("upload, fix, skip and import orders", async ({ page }) => {
  if (process.env.CI) expect(EMAIL && PASSWORD, "E2E_* variables").toBeTruthy();
  test.skip(!EMAIL || !PASSWORD, "set E2E_EMAIL and E2E_PASSWORD");

  await page.goto("/login");
  await page.getByLabel("Work email").fill(EMAIL!);
  await page.getByLabel("Password", { exact: true }).fill(PASSWORD!);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/live-ops$/);

  await page.goto("/orders?date=2026-11-19&upload=new");
  await page.getByTestId("orders-file").setInputFiles(SAMPLE);
  await expect(page.getByLabel("Address", { exact: true })).toContainText("Full Address");
  await page.getByRole("button", { name: "Check rows" }).click();
  await expect(page.getByTestId("error-count")).toHaveText("5 errors");

  const row9 = page.getByTestId("issue-row-9");
  await row9.getByLabel("Pincode").fill("110001");
  await row9.getByRole("button", { name: "Save" }).click();
  await expect(row9).toHaveCount(0);
  await page.getByTestId("issue-row-21").getByRole("button", { name: "Skip row" }).click();
  await expect(page.getByTestId("error-count")).toHaveText("3 errors");

  await page.getByRole("button", { name: /^Import \d+ valid rows$/ }).click();
  const done = page.getByTestId("import-done");
  await expect(done).toBeVisible({ timeout: 60_000 });
  // A fresh database (CI) gets all 56; a rerun locally finds them already there.
  if (process.env.CI) await expect(done).toContainText("56 orders added");

  await expect(page.getByTestId("order-row").first()).toBeVisible();
  await expect(page.getByText(/Showing 1–25 of \d+ orders/)).toBeVisible();
});
