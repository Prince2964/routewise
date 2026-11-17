import { expect, type Page } from "@playwright/test";

export const PASSWORD = "correct-horse";
export const ADMIN = "admin@sharma.test";
export const ORG_NAME = "Sharma Logistics";

export async function signIn(page: Page, email = ADMIN, password = PASSWORD) {
  await page.getByLabel("Work email").fill(email);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
}

export async function signInFresh(page: Page, email = ADMIN) {
  await page.goto("/login");
  await signIn(page, email);
  await expect(page).toHaveURL(/\/live-ops$/);
}
