import { expect, test } from "@playwright/test";

import { signInFresh } from "./helpers";

// #86: the KPI ribbon's labels and captions are never cut off ("DELIVE…" at 1600px, where the
// ribbon sat beside the title with too little room). It goes beside the title only when its
// tiles fit there, and otherwise has its own row.
const DEMO = "demo-admin@demo-logistics.test";
const WIDTHS = [1280, 1366, 1536, 1600, 1720, 1920, 2560];

test("KPI labels and captions are whole at every desktop width", async ({ page }, testInfo) => {
  test.skip(testInfo.project.name !== "desktop", "the widths are set here");
  test.setTimeout(90_000);
  await signInFresh(page, DEMO);
  for (const width of WIDTHS) {
    await page.setViewportSize({ width, height: 900 });
    await page.goto("/live-ops");
    const ribbon = page.getByTestId("kpi-ribbon");
    await expect(ribbon).toBeVisible();
    const cut = await ribbon.evaluate((el) => {
      const out: string[] = [];
      if (el.scrollWidth > el.clientWidth + 1) out.push("ribbon scrolls");
      for (const t of el.querySelectorAll("dt, [data-testid=kpi-caption]")) {
        if (t.scrollWidth > t.clientWidth + 1) out.push(t.textContent ?? "");
      }
      return out;
    });
    expect.soft(cut, `at ${width}px`).toEqual([]);
    const [k, c] = await Promise.all([ribbon.boundingBox(), page.getByTestId("top-cluster").boundingBox()]);
    const overlaps = k && c && k.x < c.x + c.width && c.x < k.x + k.width && k.y < c.y + c.height && c.y < k.y + k.height;
    expect.soft(overlaps, `the cluster covers the ribbon at ${width}px`).toBeFalsy();
    if (width === 2560) {
      await expect.soft(page.locator("[data-kpis-beside]"), "beside the title at 2560px").toHaveCount(1);
    }
    await page.screenshot({ path: testInfo.outputPath(`live-ops-${width}.png`) });
  }
});
