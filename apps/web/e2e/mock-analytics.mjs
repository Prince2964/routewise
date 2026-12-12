// GET /v1/analytics (#19) for the Playwright suite: two routes a day (one tracked by GPS), a
// day off every 7th day, and no savings when filtering by driver or vehicle (as the API does).
const DRIVERS = [
  { id: "drv-1", name: "Suresh Yadav" },
  { id: "drv-2", name: "Imran Khan" },
];

function addDays(iso, n) {
  const d = new Date(`${iso}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + n);
  return d.toISOString().slice(0, 10);
}

const ZERO = {
  routes: 0, plannedDistanceM: 0, trackedRoutes: 0, trackedPlannedDistanceM: 0, actualDistanceM: 0,
  stops: 0, delivered: 0, failed: 0, notAttempted: 0, onTimeEligible: 0, onTime: 0,
};

function add(a, b) {
  const out = { ...a };
  for (const k of Object.keys(ZERO)) out[k] += b[k];
  return out;
}

export function analyticsApi(method, url, role) {
  if (method !== "GET" || url.pathname !== "/v1/analytics") return null;
  if (!role) return [401, { error: { code: "unauthorized", message: "Sign in", requestId: "mock" } }];
  if (role === "driver") return [403, { error: { code: "forbidden", message: "Console only", requestId: "mock" } }];
  const start = url.searchParams.get("start");
  const end = url.searchParams.get("end");
  const filtered = url.searchParams.has("driverId") || url.searchParams.has("vehicleId");
  const empty = url.searchParams.get("depotId") === "depot-empty";
  const daily = [];
  let totals = { ...ZERO };
  let perDriver = DRIVERS.map(() => ({ ...ZERO }));
  for (let i = 0, d = start; d <= end; i++, d = addDays(d, 1)) {
    const works = !empty && i % 7 !== 6;
    const tracked = 20_000 + (i % 5) * 1_000;
    const routeA = works
      ? { ...ZERO, routes: 1, plannedDistanceM: tracked, trackedRoutes: 1, trackedPlannedDistanceM: tracked,
          actualDistanceM: Math.round(tracked * 1.03), stops: 21, delivered: 20, failed: 1, onTimeEligible: 15, onTime: 14 }
      : { ...ZERO };
    const routeB = works
      ? { ...ZERO, routes: 1, plannedDistanceM: 18_000, stops: 20, delivered: 19, notAttempted: 1, onTimeEligible: 10, onTime: 10 }
      : { ...ZERO };
    perDriver = [add(perDriver[0], routeA), add(perDriver[1], routeB)];
    const day = add(routeA, routeB);
    totals = add(totals, day);
    const savings = filtered ? null
      : { plans: works ? 1 : 0, baselineDistanceM: works ? 60_000 : 0, distanceM: works ? 20_000 : 0, rupeesPaise: works ? 16_000 : 0, extraPlans: 0, extraStops: 0 };
    daily.push({ ...day, date: d, savings });
  }
  const savings = filtered ? null : daily.reduce(
    (s, d) => ({ plans: s.plans + d.savings.plans, baselineDistanceM: s.baselineDistanceM + d.savings.baselineDistanceM,
      distanceM: s.distanceM + d.savings.distanceM, rupeesPaise: s.rupeesPaise + d.savings.rupeesPaise,
      extraPlans: s.extraPlans + d.savings.extraPlans, extraStops: s.extraStops + d.savings.extraStops }),
    { plans: 0, baselineDistanceM: 0, distanceM: 0, rupeesPaise: 0, extraPlans: 0, extraStops: 0 },
  );
  return [200, {
    start, end, timezone: "Asia/Kolkata", totals, savings, daily,
    drivers: totals.routes ? DRIVERS.map((driver, i) => ({ ...perDriver[i], driver })) : [],
    failureReasons: totals.failed ? [{ reason: "customer_not_available", count: totals.failed }] : [],
  }];
}
