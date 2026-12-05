import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

import { signInFresh } from "./helpers";

test("an org admin changes how long GPS history is kept (#88)", async ({ page }) => {
  await signInFresh(page);
  await page.goto("/settings");
  const gps = page.getByLabel("GPS history");
  await expect(gps).toHaveValue(/^\d+$/); // the mock's state is shared by both projects
  const axe = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
  expect(axe.violations.map((v) => `${v.id}: ${v.help} (${v.nodes.length})`)).toEqual([]);
  await gps.fill("30");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("Retention saved")).toBeVisible();
  await expect(gps).toHaveValue("30");
});

test("a dispatcher sees the periods but can't change them", async ({ page }) => {
  await signInFresh(page, "dispatch@sharma.test");
  await page.goto("/settings");
  await expect(page.getByLabel("GPS history")).toBeDisabled();
  await expect(page.getByRole("button", { name: "Save" })).toHaveCount(0);
});
