// Against the real API: an org admin adds a vehicle and a driver, links them, and deactivates
// the driver. Uses unique numbers, so it can run against a database that already has data.
import { expect, test } from "@playwright/test";

const EMAIL = process.env.E2E_EMAIL;
const PASSWORD = process.env.E2E_PASSWORD;

test("org admin manages vehicles and drivers", async ({ page }) => {
  if (process.env.CI) expect(EMAIL && PASSWORD, "E2E_* variables").toBeTruthy();
  test.skip(!EMAIL || !PASSWORD, "set E2E_EMAIL and E2E_PASSWORD");

  const n = String(Math.floor(1000 + Math.random() * 9000));
  const reg = `DL-1LA-${n}`;
  const name = `E2E Driver ${n}`;
  const phone = `98${String(Math.floor(Math.random() * 1e8)).padStart(8, "0")}`;

  await page.goto("/login");
  await page.getByLabel("Work email").fill(EMAIL!);
  await page.getByLabel("Password", { exact: true }).fill(PASSWORD!);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/live-ops$/);

  // Vehicle, typed loosely: the API normalizes the registration number.
  await page.goto("/vehicles?new=1");
  await page.getByLabel("Registration number").fill(`dl 1la ${n}`);
  await page.getByLabel("Type", { exact: true }).fill("Tata Ace Gold");
  await page.getByLabel("Capacity units").fill("180");
  await page.getByLabel("Capacity kg").fill("750");
  await page.getByRole("button", { name: "Add vehicle" }).click();
  await expect(page.getByRole("row", { name: new RegExp(reg) })).toContainText("180 units · 750 kg");

  // Driver with that vehicle as default.
  await page.goto("/drivers?new=1");
  await page.getByLabel("Name", { exact: true }).fill(name);
  await page.getByLabel("Phone", { exact: true }).fill(phone);
  await page.getByRole("combobox", { name: "Default vehicle", exact: true }).click();
  await page.getByRole("option", { name: reg, exact: true }).click();
  await page.getByRole("button", { name: "Add driver" }).click();
  const details = page.getByRole("complementary", { name });
  await expect(details).toContainText(reg);
  await expect(details).toContainText(`+91 ${phone.slice(0, 5)} ${phone.slice(5)}`);

  // Deactivate.
  await details.getByRole("link", { name: "Edit" }).click();
  await page.getByRole("switch", { name: "Active" }).click();
  await page.getByRole("button", { name: "Save changes" }).click();
  await expect(page.getByRole("row", { name: new RegExp(name) })).toContainText("Inactive");

  // The vehicle shows its default driver.
  await page.goto("/vehicles");
  await expect(page.getByRole("row", { name: new RegExp(reg) })).toContainText(name);
});
