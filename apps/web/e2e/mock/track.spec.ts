import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

// The customer's tracking page (#18): public, so no sign-in. Map tiles are blocked in tests.
test.beforeEach(async ({ page, context }) => {
  await context.clearCookies();
  await page.route("**/tiles.openfreemap.org/**", (route) => route.abort());
});

test.use({ viewport: { width: 390, height: 844 } }); // a phone

test("a customer sees their delivery without signing in, and no cookies are set", async ({ page, context }) => {
  await page.goto("/t/NextNextNextNextNext01");
  await expect(page).toHaveURL(/\/t\/NextNextNextNextNext01$/);
  await expect(page).toHaveTitle("Track your delivery");
  await expect(page.getByRole("heading", { level: 1, name: "You're next!" })).toBeVisible();
  await expect(page.getByText("Arriving around 12:30")).toBeVisible();
  await expect(page.getByText("Sharma Logistics")).toBeVisible();
  await expect(page.locator('meta[name="referrer"]')).toHaveAttribute("content", "no-referrer");
  await expect(page.locator('meta[name="robots"]')).toHaveAttribute("content", /noindex/);
  expect(await context.cookies()).toEqual([]);
  const axe = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
  expect(axe.violations.map((v) => `${v.id}: ${v.help} (${v.nodes.length})`)).toEqual([]);
});

test("delivered, expired and unknown links", async ({ page }) => {
  await page.goto("/t/DeliveredDeliveredDel1");
  await expect(page.getByRole("heading", { level: 1, name: "Delivered" })).toBeVisible();
  await expect(page.getByRole("img", { name: /Map/ })).toHaveCount(0);

  await page.goto("/t/ExpiredExpiredExpired1");
  await expect(page.getByRole("heading", { level: 1, name: "This link has expired" })).toBeVisible();

  await page.goto("/t/UnknownUnknownUnknown1");
  await expect(page.getByRole("heading", { level: 1, name: "Link not found" })).toBeVisible();
});
