// Against the real API image and worker (#12, #13). Imports orders, creates a plan and optimizes
// it in the worker through the API (solver in a separate process; straight-line distances in
// CI, which has no OSRM), reads the routes back, then opens the plan in the Route Planner.
import fs from "node:fs";
import path from "node:path";

import { type APIRequestContext, expect, test } from "@playwright/test";

const API = process.env.API_URL ?? "http://localhost:8000";
const EMAIL = process.env.E2E_EMAIL;
const PASSWORD = process.env.E2E_PASSWORD;
const SAMPLE = path.resolve(__dirname, "../../../../api/tests/fixtures/orders_delhi_ncr.csv");
const DATE = "2026-12-01";

async function poll<T>(fn: () => Promise<T>, done: (v: T) => boolean, timeoutMs = 90_000): Promise<T> {
  const until = Date.now() + timeoutMs;
  for (;;) {
    const v = await fn();
    if (done(v) || Date.now() > until) return v;
    await new Promise((r) => setTimeout(r, 1000));
  }
}

test("optimize a plan through the real API and worker, and see it in the planner", async ({
  playwright,
  page,
}) => {
  if (process.env.CI) expect(EMAIL && PASSWORD, "E2E_* variables").toBeTruthy();
  test.skip(!EMAIL || !PASSWORD, "set E2E_EMAIL and E2E_PASSWORD");
  test.setTimeout(180_000);

  const anon = await playwright.request.newContext({ baseURL: API });
  const login = await anon.post("/v1/auth/login", { data: { email: EMAIL, password: PASSWORD } });
  expect(login.ok()).toBeTruthy();
  const { accessToken } = await login.json();
  const api: APIRequestContext = await playwright.request.newContext({
    baseURL: API,
    extraHTTPHeaders: { authorization: `Bearer ${accessToken}` },
  });

  // A depot and two vans.
  const n = Math.floor(Math.random() * 9000) + 1000;
  const depot = await (
    await api.post("/v1/depots", {
      data: { name: `E2E Hub ${n}`, pincode: "110020", location: { lat: 28.5355, lng: 77.291 } },
    })
  ).json();
  for (const suffix of ["A", "B"]) {
    const res = await api.post("/v1/vehicles", {
      data: { registrationNumber: `DL-1L${suffix}-${n}`, capacity: 60, depotId: depot.id },
    });
    expect(res.status()).toBe(201);
  }

  // Orders for the date, through the import (the worker geocodes them with the fake geocoder).
  const upload = await api.post("/v1/imports", {
    multipart: { file: { name: "orders.csv", mimeType: "text/csv", buffer: fs.readFileSync(SAMPLE) } },
  });
  expect(upload.status()).toBe(201);
  const job = await upload.json();
  const mapped = await api.put(`/v1/imports/${job.id}/mapping`, {
    data: { mapping: job.mapping, deliveryDate: DATE },
  });
  expect(mapped.ok()).toBeTruthy();
  // Rows with their own date (19/11/2026) go to that date; the rest to DATE.
  expect((await api.post(`/v1/imports/${job.id}/commit`, { data: { onDuplicate: "update" } })).status()).toBe(202);
  const imported = await poll(
    async () => (await api.get(`/v1/imports/${job.id}`)).json(),
    (j) => ["done", "failed"].includes(j.status),
  );
  expect(imported.status).toBe("done");

  // Plan, optimize, read back.
  const plan = await (await api.post("/v1/plans", { data: { date: DATE, depotId: depot.id } })).json();
  expect(plan.orders).toBeGreaterThan(0);
  const started = await api.post(`/v1/plans/${plan.id}/optimize`, { data: { timeLimitS: 3 } });
  expect(started.status()).toBe(202);
  const opt = await poll(
    async () => (await api.get(`/v1/jobs/${(await started.json()).id}`)).json(),
    (j) => ["done", "failed"].includes(j.status),
  );
  expect(opt.status, opt.error ?? "").toBe("done");

  const detail = await (await api.get(`/v1/plans/${plan.id}`)).json();
  expect(detail.status).toBe("ready");
  expect(detail.routes).toBeGreaterThan(0);
  const stops = detail.routesDetail.reduce((s: number, r: { stops: unknown[] }) => s + r.stops.length, 0);
  expect(stops + detail.unserved).toBe(detail.orders);
  // CI has no OSRM: the straight-line fallback must be flagged prominently.
  if (detail.matrixSource === "haversine") {
    expect(detail.warnings[0]).toMatchObject({ code: "straight_line", level: "high" });
  }
  expect(detail.routesDetail[0].path).toBeTruthy();

  // The Route Planner shows it: routes, the map, the timeline, and a selected route's stops.
  await page.route("**/tiles.openfreemap.org/**", (r) => r.abort());
  await page.goto("/login");
  await page.getByLabel("Work email").fill(EMAIL!);
  await page.getByLabel("Password", { exact: true }).fill(PASSWORD!);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/live-ops$/);
  await page.goto(`/route-planner?date=${DATE}&depot=${depot.id}&plan=${plan.id}`);
  await expect(page.getByTestId("plan-status")).toHaveText("Ready");
  await expect(page.getByTestId("route-list").getByRole("button")).toHaveCount(detail.routes);
  await expect(page.getByTestId("planner-map")).toHaveAttribute("data-routes-drawn", String(detail.routes));
  await page.getByTestId("route-row-1").click();
  await expect(page.getByTestId("stop-list").getByRole("listitem")).toHaveCount(
    detail.routesDetail[0].stops.length,
  );
  await expect(page.getByTestId("timeline")).toBeVisible();
});
