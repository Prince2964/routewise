import AxeBuilder from "@axe-core/playwright";
import { expect, type Page, test } from "@playwright/test";

import { signInFresh } from "./helpers";

// The mock API keeps rows for the whole run, so every test uses its own numbers.
const uid = () => String(Math.floor(1000 + Math.random() * 9000));
const mobile = () => `9${String(Math.floor(Math.random() * 1e9)).padStart(9, "0")}`;

async function pick(page: Page, label: string, option: string) {
  await page.getByRole("combobox", { name: label, exact: true }).click();
  await page.getByRole("option", { name: option, exact: true }).click();
}

async function addVehicle(page: Page, reg: string, opts: { depot?: string; capacity?: string } = {}) {
  await page.goto("/vehicles?new=1");
  const panel = page.getByRole("complementary", { name: "Add vehicle" });
  await panel.getByLabel("Registration number").fill(reg);
  await panel.getByLabel("Type").fill("Tata Ace Gold");
  await panel.getByLabel("Capacity units").fill(opts.capacity ?? "200");
  if (opts.depot) await pick(page, "Depot", opts.depot);
  await panel.getByRole("button", { name: "Add vehicle" }).click();
  await expect(page).toHaveURL(/[?&]id=/);
}

async function addDriver(page: Page, name: string, phone: string) {
  await page.goto("/drivers?new=1");
  const panel = page.getByRole("complementary", { name: "Add driver" });
  await panel.getByLabel("Name", { exact: true }).fill(name);
  await panel.getByLabel("Phone", { exact: true }).fill(phone);
  await panel.getByRole("button", { name: "Add driver" }).click();
  await expect(page).toHaveURL(/[?&]id=/);
}

async function expectNoAxeViolations(page: Page) {
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  expect(results.violations.map((v) => `${v.id}: ${v.help} (${v.nodes.length})`)).toEqual([]);
}

test.beforeEach(async ({ page }) => {
  await signInFresh(page);
});

test("add, edit and deactivate a vehicle", async ({ page }) => {
  const reg = `MH-12AB-${uid()}`;
  await page.goto("/vehicles?new=1");
  await page.getByLabel("Registration number").fill(reg.toLowerCase().replaceAll("-", " "));
  await expect(page.getByText(`Saved as ${reg}`)).toBeVisible();
  await page.getByLabel("Capacity units").fill("200");
  await pick(page, "Depot", "Okhla Hub");
  await page.getByRole("button", { name: "Add vehicle" }).click();
  await expect(page.getByText("Vehicle added")).toBeVisible();

  const row = page.getByRole("row", { name: new RegExp(reg) });
  await expect(row).toContainText("200 units");
  const panel = page.getByRole("complementary", { name: "Edit vehicle" });
  await expect(panel).toContainText(`${reg} · Okhla Hub`);

  await panel.getByLabel("Capacity kg").fill("750");
  await panel.getByRole("switch", { name: "Active" }).click();
  await panel.getByRole("button", { name: "Save changes" }).click();
  await expect(page.getByText("Vehicle saved")).toBeVisible();
  await expect(row).toContainText("200 units · 750 kg");
  await expect(row).toContainText("Inactive");

  await pick(page, "Filter by status", "Active");
  await expect(page).toHaveURL(/status=active/);
  await expect(page.getByRole("row", { name: new RegExp(reg) })).toHaveCount(0);
  await pick(page, "Filter by status", "Inactive");
  await expect(page.getByRole("row", { name: new RegExp(reg) })).toBeVisible();
});

test("an unusual registration is accepted with a warning", async ({ page }) => {
  await page.goto("/vehicles?new=1");
  await page.getByLabel("Registration number").fill(`TEMP ${uid()}`);
  await expect(page.getByTestId("registration-warning")).toHaveText(
    "Unusual format — please double-check",
  );
  await page.getByLabel("Capacity units").fill("50");
  await page.getByRole("button", { name: "Add vehicle" }).click();
  await expect(page.getByText("Vehicle added")).toBeVisible();
});

test("a duplicate registration is shown under the field", async ({ page }) => {
  const reg = `KA-01F-${uid()}`;
  await addVehicle(page, reg);
  await page.goto("/vehicles?new=1");
  await page.getByLabel("Registration number").fill(reg);
  await page.getByLabel("Capacity units").fill("10");
  await page.getByRole("button", { name: "Add vehicle" }).click();
  await expect(page.getByText("A vehicle with this registration number already exists")).toBeVisible();
  await expect(page.getByLabel("Registration number")).toHaveAttribute("aria-invalid", "true");
});

test("add a driver, see the details, and get a phone conflict on edit", async ({ page }) => {
  const reg = `DL-1LA-${uid()}`;
  await addVehicle(page, reg, { depot: "Okhla Hub" });
  const taken = mobile();
  await addDriver(page, `Karan ${uid()}`, taken);

  const name = `Rahul ${uid()}`;
  await page.goto("/drivers?new=1");
  await page.getByLabel("Name", { exact: true }).fill(name);
  await page.getByLabel("Phone", { exact: true }).fill(mobile());
  await pick(page, "Default vehicle", reg);
  await page.getByRole("button", { name: "Add driver" }).click();
  await expect(page.getByText("Driver added")).toBeVisible();

  const details = page.getByRole("complementary", { name });
  await expect(details).toContainText(reg);
  await expect(details).toContainText("Okhla Hub");
  await expect(details.getByRole("link", { name: "Call" })).toHaveAttribute("href", /^tel:\+91/);

  await details.getByRole("link", { name: "Edit" }).click();
  await page.getByLabel("Phone", { exact: true }).fill(taken);
  await page.getByRole("button", { name: "Save changes" }).click();
  await expect(page.getByText("This phone number is already registered")).toBeVisible();

  // The vehicle page shows the new default driver.
  await page.goto("/vehicles");
  await expect(page.getByRole("row", { name: new RegExp(reg) })).toContainText(name);
});

test("search and the depot select filter the list and stay in the URL", async ({ page }) => {
  const noida = `UP-16C-${uid()}`;
  const okhla = `DL-2C-${uid()}`;
  await addVehicle(page, noida, { depot: "Noida Hub" });
  await addVehicle(page, okhla, { depot: "Okhla Hub" });

  await page.goto("/vehicles");
  await page.getByTestId("depot-select").click();
  await page.getByRole("option", { name: "Noida Hub" }).click();
  await expect(page).toHaveURL(/depot=/);
  await expect(page.getByRole("row", { name: new RegExp(noida) })).toBeVisible();
  await expect(page.getByRole("row", { name: new RegExp(okhla) })).toHaveCount(0);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Vehicles");
  await expect(page.getByText(/· Noida Hub/)).toBeVisible();

  await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Drivers" }).click();
  await expect(page).toHaveURL(/\/drivers\?depot=/);

  await page.goto("/vehicles");
  await page.getByRole("searchbox", { name: "Search number or driver" }).fill(okhla.slice(-4));
  await expect(page).toHaveURL(new RegExp(`q=${okhla.slice(-4)}`));
  await expect(page.getByRole("row", { name: new RegExp(okhla) })).toBeVisible();
  await expect(page.getByRole("row", { name: new RegExp(noida) })).toHaveCount(0);
});

test("an expired session mid-form is refreshed and the save goes through", async ({ page, context }) => {
  const reg = `HR-26AB-${uid()}`;
  await page.goto("/vehicles?new=1");
  await page.getByLabel("Registration number").fill(reg);
  await page.getByLabel("Capacity units").fill("120");
  // The access cookie expires while the user is typing.
  const kept = (await context.cookies()).filter((c) => c.name !== "rw_access");
  await context.clearCookies();
  await context.addCookies(kept);

  await page.getByRole("button", { name: "Add vehicle" }).click();
  await expect(page.getByText("Vehicle added")).toBeVisible();
  await expect(page.getByRole("row", { name: new RegExp(reg) })).toBeVisible();
});

test("Vehicles and Drivers have no accessibility violations", async ({ page }) => {
  await addVehicle(page, `GJ-5AB-${uid()}`);
  await expectNoAxeViolations(page);
  await addDriver(page, `Imran ${uid()}`, mobile());
  await expectNoAxeViolations(page);
  await page.goto("/drivers?new=1");
  await expectNoAxeViolations(page);
});

test.describe("phone width", () => {
  test.use({ viewport: { width: 390, height: 844 } });

  test("the edit card becomes a sheet", async ({ page }) => {
    const reg = `TN-9B-${uid()}`;
    await page.goto("/vehicles?new=1");
    const sheet = page.getByRole("dialog", { name: "Add vehicle" });
    await sheet.getByLabel("Registration number").fill(reg);
    await sheet.getByLabel("Capacity units").fill("40");
    await sheet.getByRole("button", { name: "Add vehicle" }).click();
    await expect(page.getByRole("dialog", { name: "Edit vehicle" })).toBeVisible();
    await page.getByRole("button", { name: "Close" }).click();
    await expect(page).not.toHaveURL(/id=/);
    await expect(page.getByRole("row", { name: new RegExp(reg) })).toBeVisible();
  });
});
