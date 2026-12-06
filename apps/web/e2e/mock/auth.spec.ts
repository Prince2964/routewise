import { expect, test } from "@playwright/test";

import { ADMIN, ORG_NAME, PASSWORD, signIn, signInFresh } from "./helpers";

test("signed-out visitors land on Login, then go where they were headed", async ({ page }) => {
  await page.goto("/vehicles");
  await expect(page).toHaveURL(/\/login\?next=%2Fvehicles$/);
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();

  await signIn(page);
  await expect(page).toHaveURL(/\/vehicles$/);
  await expect(page.getByRole("heading", { level: 1, name: "Vehicles" })).toBeVisible();
});

test("tokens stay in httpOnly cookies", async ({ page, context }) => {
  await signInFresh(page);
  const cookies = await context.cookies();
  const byName = Object.fromEntries(cookies.map((c) => [c.name, c]));
  expect(byName.rw_access).toMatchObject({ httpOnly: true, sameSite: "Lax", path: "/" });
  expect(byName.rw_refresh).toMatchObject({ httpOnly: true, sameSite: "Lax", path: "/api/auth" });
  expect(byName.rw_csrf.httpOnly).toBe(false);
  const visible = await page.evaluate(() => document.cookie);
  expect(visible).not.toContain("rw_access");
  expect(visible).not.toContain("rw_refresh");
});

test("wrong password shows an error and stays on Login", async ({ page }) => {
  await page.goto("/login");
  await signIn(page, ADMIN, "wrong");
  await expect(page.locator("form").getByRole("alert")).toHaveText("Wrong email or password.");
  await expect(page).toHaveURL(/\/login/);
});

test("rate limiting shows when to try again", async ({ page }) => {
  await page.goto("/login");
  await signIn(page, "limited@sharma.test", PASSWORD);
  await expect(page.locator("form").getByRole("alert")).toHaveText("Too many attempts. Try again in 2 min.");
});

test("Try the demo signs in as the demo dispatcher, without typing anything (#119)", async ({ page, context }) => {
  await page.goto("/login?next=%2Fdrivers");
  await page.getByRole("button", { name: "Try the demo" }).click();
  await expect(page).toHaveURL(/\/drivers$/);
  await expect(page.getByTestId("org-name")).toHaveText(ORG_NAME);
  const html = await page.content();
  expect(html).not.toContain("correct-horse"); // the password stays on the server
  expect((await context.cookies()).map((c) => c.name)).toContain("rw_access");
});

test("drivers are sent to the driver app", async ({ page, context }) => {
  await page.goto("/login");
  await signIn(page, "driver@sharma.test");
  await expect(page.locator("form").getByRole("alert")).toContainText(
    "Drivers sign in with the RouteWise driver app",
  );
  await expect(page).toHaveURL(/\/login/);
  const names = (await context.cookies()).map((c) => c.name);
  expect(names).not.toContain("rw_access");
});

test("an expired access token is refreshed without a new sign-in", async ({ page, context }) => {
  await signInFresh(page);
  const kept = (await context.cookies()).filter((c) => c.name !== "rw_access");
  await context.clearCookies();
  await context.addCookies(kept);

  await page.goto("/drivers");
  await expect(page).toHaveURL(/\/drivers$/);
  await expect(page.getByTestId("org-name")).toHaveText(ORG_NAME);
  const access = (await context.cookies()).find((c) => c.name === "rw_access");
  // Rotated at least once. Link prefetches may refresh too (the API allows refresh-token reuse
  // within a grace period for exactly this), so don't count rotations.
  const value = decodeURIComponent(access?.value ?? "");
  expect(value).toMatch(new RegExp(`^access:${ADMIN}:\\d+$`));
  expect(value).not.toBe(`access:${ADMIN}:1`);
});

test("signed-in users skip Login", async ({ page }) => {
  await signInFresh(page);
  await page.goto("/login");
  await expect(page).toHaveURL(/\/live-ops$/);
});

test("log out ends the session", async ({ page }) => {
  await signInFresh(page);
  await page.getByTestId("user-menu").click();
  await page.getByRole("menuitem", { name: "Log out" }).click();
  await expect(page).toHaveURL(/\/login$/);

  await page.goto("/orders");
  await expect(page).toHaveURL(/\/login\?next=%2Forders$/);
});
