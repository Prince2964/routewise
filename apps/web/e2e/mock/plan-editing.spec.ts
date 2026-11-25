import AxeBuilder from "@axe-core/playwright";
import { expect, type Locator, type Page, test } from "@playwright/test";

import { signInFresh } from "./helpers";

// Manual edits and publishing (#14). Every test edits its own plan: e2e/mock-plans.mjs gives
// each date from 2050 on a fresh ready plan (3 routes, R2 full to capacity, 2 unserved orders).
// 2020 dates are ready plans in the past. Map tiles are blocked.
const DISPATCHER = "dispatch@sharma.test";

function editableDate(): string {
  const d = new Date(Date.UTC(2050, 0, 1) + Math.floor(Math.random() * 365 * 30) * 86_400_000);
  return d.toISOString().slice(0, 10);
}

async function expectNoAxeViolations(page: Page, { menuOpen = false } = {}) {
  let axe = new AxeBuilder({ page })
    .exclude("[data-testid=planner-map]")
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]);
  // An open Radix menu sets aria-hidden on the rest of the page and traps focus inside the
  // menu, so the hidden links and buttons can't be reached; axe still counts them.
  if (menuOpen) axe = axe.disableRules(["aria-hidden-focus"]);
  const results = await axe.analyze();
  expect(results.violations.map((v) => `${v.id}: ${v.help} (${v.nodes.length})`)).toEqual([]);
}

async function openPlan(page: Page, date: string, route?: number) {
  await page.goto(`/route-planner?date=${date}`);
  await expect(page.getByTestId("plan-status")).toHaveText("Ready");
  if (route) {
    await page.getByTestId(`route-row-${route}`).click();
    await expect(page.getByTestId("stops-panel")).toBeVisible();
  }
}

const panel = (page: Page) => page.getByTestId("stops-panel");
const stops = (page: Page) => panel(page).getByTestId("stop");
const names = (page: Page) => stops(page).locator(".font-semibold.truncate").allTextContents();

/** A pointer drag that dnd-kit sees (it starts after 6 px of movement). */
async function drag(page: Page, from: Locator, to: Locator, { hold }: { hold?: () => Promise<void> } = {}) {
  const a = (await from.boundingBox())!;
  const b = (await to.boundingBox())!;
  await page.mouse.move(a.x + a.width / 2, a.y + a.height / 2);
  await page.mouse.down();
  await page.mouse.move(a.x + a.width / 2, a.y + a.height / 2 + 12, { steps: 4 });
  await page.mouse.move(b.x + b.width / 2, b.y + b.height / 2, { steps: 20 });
  if (hold) await hold();
  await page.mouse.up();
}

/** The header's Undo (toasts have their own). */
const undoButton = (page: Page) => page.getByRole("main").getByRole("button", { name: "Undo", exact: true });

/** The toast after an edit; it carries Undo. */
const toast = (page: Page, text: string | RegExp) => page.locator("[data-sonner-toast]").filter({ hasText: text });

test.beforeEach(async ({ page }) => {
  await page.route("**/tiles.openfreemap.org/**", (r) => r.abort());
  await signInFresh(page);
});

test("drag to reorder within a route; the edit is saved and recalculated", async ({ page }) => {
  await openPlan(page, editableDate(), 1);
  const before = await names(page);
  expect(before).toHaveLength(4);
  await expect(panel(page).getByText("Drag to reorder")).toBeVisible();

  await drag(page, stops(page).nth(0).getByTestId("drag-handle"), stops(page).nth(2));
  await expect(toast(page, `Moved ${before[0]} to stop 3`)).toBeVisible();
  await expect.poll(() => names(page)).toEqual([before[1], before[2], before[0], before[3]]);
  // Numbered again, with new times from the API.
  await expect(stops(page).nth(2).locator("span.rounded-full").first()).toHaveText("3");
  await expect(stops(page).first().getByTestId("stop-eta")).toHaveText(/^Arrives \d{2}:\d{2}$/);
  await expect(page.getByTestId("route-row-1").getByRole("img", { name: "Edited by hand" })).toBeVisible();
  await expect(panel(page).getByText("Edited", { exact: true })).toBeVisible();
  await expect(page.getByTestId("last-change")).toHaveText(/^Edited by Priya Sharma · \d{2}:\d{2}$/);
  await expectNoAxeViolations(page);

  // Saved to the API: a refresh keeps it.
  await page.reload();
  await expect.poll(() => names(page)).toEqual([before[1], before[2], before[0], before[3]]);
});

test("drag a stop onto another route's row: it moves, and the full route warns", async ({ page }) => {
  await openPlan(page, editableDate(), 1);
  const [first] = await names(page);
  await expect(page.getByTestId("route-row-2")).toContainText("5 stops");
  await expect(page.getByTestId("route-row-2").getByTestId("route-warning")).toHaveCount(0);

  await drag(page, stops(page).first().getByTestId("drag-handle"), page.getByTestId("route-row-2"));
  await expect(toast(page, `Moved ${first} to R2`)).toBeVisible();
  await expect(page.getByTestId("route-row-1")).toContainText("3 stops");
  await expect(page.getByTestId("route-row-2")).toContainText("6 stops");
  // R2 was full: over capacity is a warning, not a block.
  await expect(page.getByTestId("route-row-2").getByTestId("route-warning")).toHaveAttribute(
    "aria-label",
    /^Over capacity by \d+$/,
  );
  await expect(page.getByTestId("manual-edits")).toHaveText(/^manual edits: [+−][\d.]+ km( \(₹[\d,]+\))?$/);

  await page.getByTestId("route-row-2").click();
  await expect(panel(page).getByTestId("route-problems")).toContainText("Over capacity by");
  await expect(stops(page).last()).toContainText(first);
});

test("drag an unserved order into a route (with 'Drop here'), and a stop back to unserved", async ({ page }) => {
  await openPlan(page, editableDate(), 1);
  const unserved = page.getByTestId("unserved");
  await expect(unserved).toContainText("2 orders unserved");
  await unserved.getByText("Review").click();

  // Onto stop 2 of the open route: "Drop here" shows where it lands.
  await drag(page, unserved.getByRole("button", { name: "Drag Kavita Rao" }), stops(page).nth(1), {
    hold: () => expect(panel(page).getByTestId("drop-here")).toBeVisible(),
  });
  await expect(toast(page, "Added Kavita Rao to R1")).toBeVisible();
  await expect.poll(async () => (await names(page))[1]).toBe("Kavita Rao");
  await expect(page.getByTestId("unserved")).toContainText("1 order unserved");

  // And back off the route, onto the unserved box.
  await drag(page, stops(page).nth(1).getByTestId("drag-handle"), page.getByTestId("unserved"));
  await expect(toast(page, "Took Kavita Rao off R1")).toBeVisible();
  await expect(page.getByTestId("unserved")).toContainText("2 orders unserved");
  await expect(page.getByTestId("unserved")).toContainText("Taken off its route");
  await expect(stops(page)).toHaveCount(4);
});

test("every drag has a menu alternative, usable from the keyboard", async ({ page }) => {
  await openPlan(page, editableDate(), 1);
  const [a, b] = await names(page);

  // Move down, from the keyboard.
  await panel(page).getByRole("button", { name: `Actions for ${a}` }).focus();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("menuitem", { name: "Move up" })).toHaveAttribute("aria-disabled", "true");
  await page.getByRole("menuitem", { name: "Move down" }).focus();
  await page.keyboard.press("Enter");
  await expect(toast(page, `Moved ${a} to stop 2`)).toBeVisible();
  await expect.poll(async () => (await names(page)).slice(0, 2)).toEqual([b, a]);
  await expectNoAxeViolations(page);

  // Move to another route.
  await panel(page).getByRole("button", { name: `Actions for ${b}` }).click();
  await page.getByRole("menuitem", { name: "Move to route" }).click();
  await page.getByRole("menuitem", { name: /Imran Khan/ }).click();
  await expect(toast(page, `Moved ${b} to R3`)).toBeVisible();
  await expect(page.getByTestId("route-row-3")).toContainText("7 stops");

  // Remove from route.
  await panel(page).getByRole("button", { name: `Actions for ${a}` }).click();
  await page.getByRole("menuitem", { name: "Remove from route" }).click();
  await expect(toast(page, `Took ${a} off R1`)).toBeVisible();
  await expect(stops(page)).toHaveCount(2);

  // Unserved order onto a route.
  await page.getByTestId("unserved").getByText("Review").click();
  await page.getByRole("button", { name: "Actions for Arjun Malik" }).click();
  await page.getByRole("menuitem", { name: "Add to route" }).click();
  await page.getByRole("menuitem", { name: /Ravi Kumar/ }).click();
  await expect(toast(page, "Added Arjun Malik to R1")).toBeVisible();
  await expect(stops(page).last()).toContainText("Arjun Malik");
});

test("undo: from the toast, the button and Ctrl+Z; it survives a refresh", async ({ page }) => {
  await openPlan(page, editableDate(), 1);
  const original = await names(page);
  const undo = undoButton(page);
  await expect(undo).toBeDisabled();

  const moveDown = async (name: string) => {
    await panel(page).getByRole("button", { name: `Actions for ${name}` }).click();
    await page.getByRole("menuitem", { name: "Move down" }).click();
    await expect(toast(page, `Moved ${name} to stop`)).toBeVisible();
  };

  // The toast's Undo.
  await moveDown(original[0]);
  await toast(page, `Moved ${original[0]}`).getByRole("button", { name: "Undo" }).click();
  await expect(toast(page, "Undone")).toBeVisible();
  await expect.poll(() => names(page)).toEqual(original);

  // The header button, after a refresh.
  await moveDown(original[0]);
  await page.reload();
  await expect(undo).toBeEnabled();
  await undo.click();
  await expect.poll(() => names(page)).toEqual(original);
  await expect(page.getByTestId("manual-edits")).toHaveCount(0);

  // Ctrl+Z.
  await moveDown(original[2]);
  await page.locator("body").click({ position: { x: 700, y: 400 } });
  await page.keyboard.press("Control+z");
  await expect.poll(() => names(page)).toEqual(original);
  await expect(undo).toBeDisabled();
});

test("two dispatchers: a stale edit gets 'plan changed, reload', and undo is only your own", async ({
  page,
  browser,
}) => {
  const date = editableDate();
  await openPlan(page, date, 1);
  const [first] = await names(page);

  // Rahul edits the same plan in another browser.
  const other = await browser.newContext({ viewport: page.viewportSize()! });
  const rahul = await other.newPage();
  await rahul.route("**/tiles.openfreemap.org/**", (r) => r.abort());
  await signInFresh(rahul, DISPATCHER);
  await openPlan(rahul, date, 3);
  const theirs = (await names(rahul))[0];
  await panel(rahul).getByRole("button", { name: `Actions for ${theirs}` }).click();
  await rahul.getByRole("menuitem", { name: "Move down" }).click();
  await expect(toast(rahul, `Moved ${theirs} to stop 2`)).toBeVisible();
  await other.close();

  // Priya's page is now stale: her edit is refused and nothing more can be edited.
  await panel(page).getByRole("button", { name: `Actions for ${first}` }).click();
  await page.getByRole("menuitem", { name: "Move down" }).click();
  const banner = page.getByTestId("plan-changed");
  await expect(banner).toHaveText(/Rahul Verma changed this plan at \d{2}:\d{2}\. Reload to see the latest version\./);
  await expect(banner).toHaveRole("alert");
  await expect(panel(page).getByTestId("drag-handle")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Publish to drivers" })).toBeDisabled();
  await expect.poll(async () => (await names(page))[0]).toBe(first); // the optimistic move is rolled back
  await expectNoAxeViolations(page);

  await banner.getByRole("button", { name: "Reload" }).click();
  await expect(banner).toHaveCount(0);
  await expect(page.getByTestId("last-change")).toHaveText(/^Edited by Rahul Verma/);
  await expect(panel(page).getByTestId("drag-handle").first()).toBeVisible();
  // The latest edit is Rahul's: Priya can't undo it, and the tooltip says why.
  await expect(undoButton(page)).toBeDisabled();
  await undoButton(page).locator("..").hover();
  await expect(page.getByTestId("undo-why").first()).toHaveText("Latest change was by Rahul Verma — you can't undo it");
});

test("re-optimize after edits asks whether to keep them", async ({ page }) => {
  await openPlan(page, editableDate(), 1);
  const [first] = await names(page);
  await panel(page).getByRole("button", { name: `Actions for ${first}` }).click();
  await page.getByRole("menuitem", { name: "Remove from route" }).click();
  await expect(toast(page, `Took ${first} off R1`)).toBeVisible();

  await page.getByRole("button", { name: "Re-optimize" }).click();
  const dialog = page.getByRole("alertdialog", { name: "Keep your changes?" });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByRole("button", { name: "Start over" })).toBeVisible();
  await expectNoAxeViolations(page);
  await dialog.getByRole("button", { name: "Keep my changes" }).click();
  await expect(page.getByTestId("optimize-done")).toContainText("Plan ready", { timeout: 20_000 });
});

test("publish with violations needs a confirmation; then the plan is read-only until unpublished", async ({
  page,
}) => {
  await openPlan(page, editableDate(), 1);
  const [first] = await names(page);
  // R2 is full: one more stop puts it over capacity.
  await panel(page).getByRole("button", { name: `Actions for ${first}` }).click();
  await page.getByRole("menuitem", { name: "Move to route" }).click();
  await page.getByRole("menuitem", { name: /Suresh Yadav/ }).click();
  await expect(toast(page, `Moved ${first} to R2`)).toBeVisible();

  await page.getByRole("button", { name: "Publish to drivers" }).click();
  const confirm = page.getByRole("alertdialog", { name: "Publish with 1 warning?" });
  await expect(confirm.getByTestId("publish-warnings")).toHaveText(/^DL-1LC-4501: \d+ \/ \d+ units$/);
  await expectNoAxeViolations(page);
  await confirm.getByRole("button", { name: "Keep editing" }).click();
  await expect(confirm).toHaveCount(0);
  await expect(page.getByTestId("plan-status")).toHaveText("Ready");

  await page.getByRole("button", { name: "Publish to drivers" }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Publish anyway" }).click();
  await expect(toast(page, "Published: 3 routes sent to drivers")).toBeVisible();
  await expect(page.getByTestId("plan-status")).toHaveText("Published");
  await expect(page.getByTestId("last-change")).toHaveText(/^Published by Priya Sharma/);

  // Read-only: no dragging, menus, undo or re-optimize; unserved orders were released.
  await expect(panel(page).getByTestId("stop")).toHaveCount(3);
  await expect(panel(page).getByTestId("drag-handle")).toHaveCount(0);
  await expect(panel(page).getByTestId("stop-menu")).toHaveCount(0);
  await expect(undoButton(page)).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Re-optimize" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Publish to drivers" })).toHaveCount(0);
  await expect(page.getByTestId("unserved")).toHaveCount(0);
  await expectNoAxeViolations(page);

  // A route's driver can still change (it hasn't started), but a published route needs one.
  await page.getByTestId("driver-menu-1").click();
  await expect(page.getByRole("menuitemradio", { name: "No driver" })).toHaveCount(0);
  await page.getByRole("menuitemradio", { name: "Rakesh Tiwari" }).click();
  await expect(page.getByTestId("route-row-1")).toContainText("Rakesh Tiwari");

  await page.getByRole("button", { name: "Unpublish" }).click();
  await page.getByRole("alertdialog", { name: "Unpublish this plan?" }).getByRole("button", { name: "Unpublish" }).click();
  await expect(toast(page, "Unpublished: the plan can be edited again")).toBeVisible();
  await expect(page.getByTestId("plan-status")).toHaveText("Ready");
  await expect(panel(page).getByTestId("drag-handle").first()).toBeVisible();
});

test("publishing is blocked by a route without a driver; the picker won't double-book", async ({ page }) => {
  await openPlan(page, editableDate());
  await page.getByTestId("driver-menu-1").click();
  // Drivers on other routes can't be picked.
  await expect(page.getByRole("menuitemradio", { name: /Suresh Yadav/ })).toHaveAttribute("aria-disabled", "true");
  await expect(page.getByRole("menuitemradio", { name: /Suresh Yadav/ })).toContainText("on R2");
  await expectNoAxeViolations(page, { menuOpen: true });
  await page.getByRole("menuitemradio", { name: "No driver" }).click();
  await expect(page.getByTestId("route-row-1")).toContainText("No driver");

  await page.getByRole("button", { name: "Publish to drivers" }).click();
  const dialog = page.getByRole("alertdialog", { name: "This plan can't be published yet" });
  await expect(dialog.getByTestId("publish-blocks")).toHaveText("DL-1LC-4500 has no driver");
  await dialog.getByRole("button", { name: "OK" }).click();
  await expect(page.getByTestId("plan-status")).toHaveText("Ready");

  // Picking a driver again clears it.
  await page.getByTestId("driver-menu-1").click();
  await page.getByRole("menuitemradio", { name: "Sanjay Gupta" }).click();
  await expect(page.getByTestId("route-row-1")).toContainText("Sanjay Gupta");
  await page.getByRole("button", { name: "Publish to drivers" }).click();
  await expect(page.getByTestId("plan-status")).toHaveText("Published");
});

test("a plan for a past date can't be published", async ({ page }) => {
  const d = new Date(Date.UTC(2020, 0, 1) + Math.floor(Math.random() * 360) * 86_400_000);
  await openPlan(page, d.toISOString().slice(0, 10));
  await page.getByRole("button", { name: "Publish to drivers" }).click();
  await expect(page.getByRole("alertdialog").getByTestId("publish-blocks")).toContainText("which has passed");
});

test("route km are never cut off, even at 3 digits beside a long registration", async ({ page }) => {
  await page.goto("/route-planner?date=2030-01-18");
  for (const [n, km] of [
    [1, "116 km"],
    [2, "249 km"],
  ] as const) {
    const row = page.getByTestId(`route-row-${n}`);
    const box = row.getByTestId("route-stops-km");
    await expect(box).toHaveText(new RegExp(` · ${km}$`));
    expect(await box.evaluate((e) => e.scrollWidth <= e.clientWidth)).toBe(true);
    const [r, b] = [(await row.boundingBox())!, (await box.boundingBox())!];
    expect(b.x + b.width).toBeLessThanOrEqual(r.x + r.width);
  }
  // A very long registration gives way instead; an ordinary one shows in full (1366 and 1024).
  const reg = page.getByTestId("route-row-1").getByText("HR-55AB-1234-TEMPORARY-PERMIT");
  expect(await reg.evaluate((e) => e.scrollWidth > e.clientWidth)).toBe(true);
  const plain = page.getByTestId("route-row-3").getByText("DL-1LC-4502");
  expect(await plain.evaluate((e) => e.scrollWidth <= e.clientWidth)).toBe(true);
  // The driver button doesn't cover the load.
  const [btn, load] = [
    (await page.getByTestId("driver-menu-3").boundingBox())!,
    (await page.getByTestId("route-row-3").getByText(/\d+ \/ 40/).boundingBox())!,
  ];
  expect(btn.y + btn.height).toBeLessThanOrEqual(load.y + 1);
});

test("a published plan polls only the drivers' progress (#17), not the whole page", async ({ page }) => {
  await page.clock.install();
  await openPlan(page, editableDate());
  await page.getByRole("button", { name: "Publish to drivers" }).click();
  await expect(page.getByTestId("plan-status")).toHaveText("Published");

  const pages: string[] = [];
  page.on("request", (r) => {
    if (r.headers()["rsc"]) pages.push(r.url());
  });
  const poll = page.waitForResponse((r) => /\/api\/plans\/[^/]+\/progress$/.test(r.url()));
  await page.clock.runFor(61_000);
  expect((await poll).status()).toBe(200);
  await expect(page.getByTestId("plan-status")).toHaveText("Published");
  expect(pages).toEqual([]);
});
