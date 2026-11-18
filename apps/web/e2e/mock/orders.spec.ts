import path from "node:path";

import AxeBuilder from "@axe-core/playwright";
import { expect, type Page, test } from "@playwright/test";

import { signInFresh } from "./helpers";

const SAMPLE = path.resolve(__dirname, "../../../../api/tests/fixtures/orders_delhi_ncr.csv");

// The mock keeps orders for the whole run: each test uses its own (random) delivery date.
function uniqueDate(): string {
  const d = new Date(Date.UTC(2031, 0, 1) + Math.floor(Math.random() * 3650) * 86_400_000);
  return d.toISOString().slice(0, 10);
}

async function expectNoAxeViolations(page: Page) {
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  expect(results.violations.map((v) => `${v.id}: ${v.help} (${v.nodes.length})`)).toEqual([]);
}

async function uploadAndCheck(page: Page, date: string) {
  await page.goto(`/orders?date=${date}`);
  await expect(page.getByText(/^No orders for /)).toBeVisible();
  await page.getByRole("link", { name: "Upload orders" }).first().click();
  await expect(page).toHaveURL(/upload=new/);
  await page.getByTestId("orders-file").setInputFiles(SAMPLE);
  await expect(page.getByRole("heading", { name: "Match your columns" })).toBeVisible();
  await expect(page).toHaveURL(/upload=[0-9a-f-]{36}/);
  await expect(page.getByLabel("Order ref", { exact: true })).toContainText("AWB No.");
  await expect(page.getByLabel("Address", { exact: true })).toContainText("Full Address");
  await page.getByRole("button", { name: "Check rows" }).click();
  await expect(page.getByTestId("error-count")).toHaveText("5 errors");
}

test.beforeEach(async ({ page }) => {
  await signInFresh(page);
});

test("upload a file, fix and skip rows, import, and see the orders", async ({ page }) => {
  const date = uniqueDate();
  await uploadAndCheck(page, date);
  await expect(page.getByTestId("valid-count")).toHaveText("55 valid");

  const row9 = page.getByTestId("issue-row-9");
  await expect(row9).toContainText("Pincode '11001' must be 6 digits");
  await row9.getByLabel("Pincode").fill("110001");
  await row9.getByRole("button", { name: "Save" }).click();
  await expect(row9).toHaveCount(0);

  await page.getByTestId("issue-row-21").getByRole("button", { name: "Skip row" }).click();
  await expect(page.getByTestId("issue-row-21")).toHaveCount(0);
  await expect(page.getByTestId("error-count")).toHaveText("3 errors");
  await expect(page.getByText("1 row skipped.")).toBeVisible();

  await page.getByRole("button", { name: "Import 56 valid rows" }).click();
  await expect(page.getByRole("progressbar", { name: "Placing pins" })).toBeVisible();
  await expect(page.getByTestId("import-done")).toContainText("56 orders added");

  await expect(page.getByTestId("order-row")).toHaveCount(25);
  await expect(page.getByText("Showing 1–25 of 56 orders")).toBeVisible();
  await expect(page.getByRole("navigation", { name: "Order views" })).toContainText("Needs review2");
  // One line per window; masked phones; COD in rupees.
  const first = page.getByTestId("order-row").first();
  await expect(first).toContainText(/\d{2}:\d{2}–\d{2}:\d{2}/);
  await expect(first).toContainText("+91 90•••");

  await page.getByRole("link", { name: "Review 2 pins" }).click();
  await expect(page).toHaveURL(/tab=needs_review/);
  await expect(page.getByTestId("order-row")).toHaveCount(2);
  await expect(page.getByText("Check pin", { exact: true })).toBeVisible();
  await expect(page.getByText("Approx.", { exact: true })).toBeVisible();

  await page.getByRole("link", { name: "Page 2" }).waitFor({ state: "detached" });
  await page.goto(`/orders?date=${date}&page=3`);
  await expect(page.getByTestId("order-row")).toHaveCount(6);
});

test("the Address column is required", async ({ page }) => {
  await page.goto(`/orders?date=${uniqueDate()}&upload=new`);
  await page.getByTestId("orders-file").setInputFiles(SAMPLE);
  await expect(page).toHaveURL(/upload=[0-9a-f-]{36}/);
  await page.getByLabel("Address", { exact: true }).click();
  await page.getByRole("option", { name: "Not in my file" }).click();
  await expect(page.getByText("Choose the Address column.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Check rows" })).toBeDisabled();
});

test("fix and re-upload starts over", async ({ page }) => {
  await uploadAndCheck(page, uniqueDate());
  await page.getByRole("button", { name: "Fix and re-upload" }).click();
  await expect(page).toHaveURL(/upload=new/);
  await expect(page.getByRole("button", { name: "Choose file" })).toBeVisible();
});

test("the template downloads", async ({ page }) => {
  await page.goto("/orders");
  await page.getByRole("button", { name: "Download template" }).click();
  const download = page.waitForEvent("download");
  await page.getByRole("menuitem", { name: "CSV" }).click();
  expect((await download).suggestedFilename()).toBe("routewise-orders.csv");
});

test("Orders and the upload panel have no accessibility violations", async ({ page }) => {
  const date = uniqueDate();
  await page.goto(`/orders?date=${date}`);
  await expectNoAxeViolations(page);
  await uploadAndCheck(page, date);
  await expectNoAxeViolations(page);
});

test.describe("phone width", () => {
  test.use({ viewport: { width: 390, height: 844 } });

  test("the upload panel is a sheet", async ({ page }) => {
    await page.goto("/orders?upload=new");
    const sheet = page.getByRole("dialog", { name: "Upload orders" });
    await expect(sheet.getByRole("button", { name: "Choose file" })).toBeVisible();
    await page.getByRole("button", { name: "Close" }).click();
    await expect(page).not.toHaveURL(/upload=/);
  });
});

test.describe("pin review", () => {
  test.beforeEach(async ({ page }) => {
    // Never depend on the tile server in tests: the pin and the form work without tiles.
    await page.route("**/tiles.openfreemap.org/**", (r) => r.abort());
  });

  test("fix a flagged pin by typing coordinates, then by dragging", async ({ page }) => {
    const date = uniqueDate();
    await uploadAndCheck(page, date);
    await page.getByRole("button", { name: /^Import \d+ valid rows$/ }).click();
    await expect(page.getByTestId("import-done")).toBeVisible();
    await page.getByRole("link", { name: /^Review \d+ pins$/ }).click();
    await expect(page.getByTestId("order-row")).toHaveCount(2);

    await page.getByRole("link", { name: /review pin for / }).first().click();
    const card = page.getByRole("complementary", { name: "Check pin" });
    await expect(card.getByTestId("review-reason")).toHaveText(
      "The address was found in a different pincode than the one given.",
    );
    await expect(card.getByText(/Dashed ring: centre of pincode \d{6} \(South Delhi\), approximate\./)).toBeVisible();

    // Swapped coordinates are caught before saving.
    await card.getByLabel("Coordinates").fill("77.2190, 28.5291");
    await card.getByRole("button", { name: "Save pin" }).click();
    await expect(card.getByRole("alert")).toContainText("outside India");

    await card.getByLabel("Coordinates").fill("28.5291, 77.2190");
    await card.getByRole("button", { name: "Save pin" }).click();
    await expect(page.getByText("Pin saved.")).toBeVisible();
    // On to the next flagged order (the pincode-centre one).
    await expect(page.getByRole("complementary", { name: "Check pin" }).getByTestId("review-reason")).toHaveText(
      "The address wasn't found, so the pin is at the pincode's centre.",
    );

    // Drag the pin: the coordinates follow.
    const marker = page.getByTestId("pin-marker");
    await expect(marker).toBeVisible();
    const field = page.getByLabel("Coordinates");
    const before = await field.inputValue();
    const box = (await marker.boundingBox())!;
    await page.mouse.move(box.x + box.width / 2, box.y + box.height - 2);
    await page.mouse.down();
    await page.mouse.move(box.x + box.width / 2 + 60, box.y + box.height + 30, { steps: 8 });
    await page.mouse.up();
    await expect(field).not.toHaveValue(before);
    await page.getByRole("button", { name: "Save pin" }).click();
    await expect(page.getByRole("navigation", { name: "Order views" })).toContainText("Needs review0");
  });

  test("the review card has no accessibility violations", async ({ page }) => {
    const date = uniqueDate();
    await uploadAndCheck(page, date);
    await page.getByRole("button", { name: /^Import \d+ valid rows$/ }).click();
    await expect(page.getByTestId("import-done")).toBeVisible();
    await page.goto(`/orders?date=${date}&tab=needs_review`);
    await page.getByRole("link", { name: /review pin for / }).first().click();
    await expect(page.getByLabel("Coordinates")).toBeVisible();
    const results = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
      .exclude(".maplibregl-canvas-container")
      .analyze();
    expect(results.violations.map((v) => `${v.id}: ${v.help} (${v.nodes.length})`)).toEqual([]);
  });
});
