// Against the real API: sign in as a seeded org admin, see the org in the header, log out.
import { expect, test } from "@playwright/test";

const EMAIL = process.env.E2E_EMAIL;
const PASSWORD = process.env.E2E_PASSWORD;
const ORG_NAME = process.env.E2E_ORG_NAME;

test("org admin signs in, sees the org name, and logs out", async ({ page }) => {
  // In CI a missing variable must fail the job, not skip the only real-API test.
  if (process.env.CI) expect(EMAIL && PASSWORD && ORG_NAME, "E2E_* variables").toBeTruthy();
  test.skip(!EMAIL || !PASSWORD || !ORG_NAME, "set E2E_EMAIL, E2E_PASSWORD and E2E_ORG_NAME");

  await page.goto("/live-ops");
  await expect(page).toHaveURL(/\/login\?next=%2Flive-ops$/);
  await page.getByLabel("Work email").fill(EMAIL!);
  await page.getByLabel("Password", { exact: true }).fill(PASSWORD!);
  await page.getByRole("button", { name: "Sign in" }).click();

  await expect(page).toHaveURL(/\/live-ops$/);
  await expect(page.getByTestId("org-name")).toHaveText(ORG_NAME!);
  // Live Ops (#17): a ticket from our route handler, then the API's WebSocket (Origin checked).
  await expect(page.getByTestId("live-status")).toHaveText("Live", { timeout: 15_000 });

  await page.getByTestId("user-menu").click();
  await page.getByRole("menuitem", { name: "Log out" }).click();
  await expect(page).toHaveURL(/\/login$/);
  await page.goto("/live-ops");
  await expect(page).toHaveURL(/\/login\?next=%2Flive-ops$/);
});
