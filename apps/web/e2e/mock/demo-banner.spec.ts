import { expect, test, type Page } from "@playwright/test";

import { signInFresh } from "./helpers";

// #120: a demo org's banner, and the top-right cluster beside it, never cover a page's
// controls (they covered the Route Planner's Optimize / Publish at ~1350px).
const DEMO = "demo-admin@demo-logistics.test";
const PAGES: [string, string][] = [
  ["Live Ops", "/live-ops"],
  ["Route Planner", "/route-planner?date=2030-01-15"],
  ["Orders", "/orders"],
  ["Analytics", "/analytics"],
  ["Settings", "/settings"],
];
const WIDTHS = [768, 1024, 1280, 1366, 1920];

/** Controls a floating box covers ("banner: Optimize"), outside the box itself. */
async function covered(page: Page): Promise<string[]> {
  return page.evaluate(() => {
    const hit = (a: DOMRect, b: DOMRect) =>
      a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom;
    const label = (el: Element) =>
      (el.getAttribute("aria-label") ?? el.textContent ?? el.tagName).trim().slice(0, 40);
    const boxes = (["demo-banner", "top-cluster"] as const)
      .map((id) => [id, document.querySelector(`[data-testid="${id}"]`)] as const)
      .filter((b): b is readonly ["demo-banner" | "top-cluster", Element] => b[1] !== null);
    const controls = [
      ...document.querySelectorAll('button, a[href], select, input, textarea, [role="button"], [role="combobox"], [role="tab"]'),
    ].filter((el) => {
      const r = el.getBoundingClientRect();
      const s = getComputedStyle(el);
      return r.width > 2 && r.height > 2 && s.visibility !== "hidden" && s.display !== "none";
    });
    const out: string[] = [];
    for (const [id, box] of boxes) {
      const b = box.getBoundingClientRect();
      for (const el of controls) {
        if (!box.contains(el) && hit(el.getBoundingClientRect(), b)) out.push(`${id}: ${label(el)}`);
      }
    }
    return out;
  });
}

test("the demo banner and the top-right cluster cover no control, on any page or width", async ({
  page,
}, testInfo) => {
  test.skip(testInfo.project.name !== "desktop", "the widths are set here, tablet ones too");
  test.setTimeout(120_000); // 25 page loads: over the default 30 s on a busy machine
  await signInFresh(page, DEMO);
  for (const [name, path] of PAGES) {
    for (const width of WIDTHS) {
      await page.setViewportSize({ width, height: width < 1100 ? 1024 : 800 });
      await page.goto(path);
      await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible();
      await expect(page.getByTestId("demo-banner")).toBeVisible();
      expect.soft(await covered(page), `${name} at ${width}px`).toEqual([]);
    }
  }
});
