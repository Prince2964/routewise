// Plans and optimize jobs for the mock API (#13). In memory, shared by every test in a run.
//   2030-01-15  Okhla Hub: a ready plan, 12 routes (R11+ dashed, R3 an approximate line),
//               warnings, 2 unserved orders, and km / ₹ saved, 2 more stops and 1 van fewer
//               than the baseline.
//   2030-01-16  Okhla Hub: a draft with 18 orders; Optimize runs a job that moves through its
//               stages one poll at a time, then the plan has 4 routes.
//   2030-01-17  Okhla Hub: ready, 3 routes, the plan served fewer stops than the baseline
//               (no savings shown).
//   2040+       any date gets its own Okhla draft (18 orders) on first look, so parallel tests
//               can each optimize one.
import { randomUUID } from "node:crypto";

import { DEPOTS } from "./mock-fleet.mjs";

const H = 3600;
const DEPOT = DEPOTS[0];
const DRIVERS = ["Ravi Kumar", "Suresh Yadav", "Imran Khan", "Amit Sharma", "Deepak Singh", "Mohd. Arif",
  "Vikram Chauhan", "Sunil Rawat", "Pooja Verma", "Karan Mehta", "Neeraj Tomar", "Ajay Bisht"];
const AREAS = ["Saket", "Lajpat Nagar", "Kalkaji", "Nehru Place", "Jasola", "Sarita Vihar", "Greater Kailash",
  "Malviya Nagar"];
const CUSTOMERS = ["Neha Gupta", "Rohit Malhotra", "Farhan Ali", "Priya Nair", "Gurpreet Kaur", "Anil Bansal"];

// Encoded polyline, precision 6 (as the API sends route paths).
function encode(points) {
  let out = "";
  let lastLat = 0;
  let lastLng = 0;
  const chunk = (v) => {
    let value = v < 0 ? ~(v * 2) : v * 2;
    let s = "";
    while (value >= 0x20) {
      s += String.fromCharCode((0x20 | (value & 0x1f)) + 63);
      value = Math.floor(value / 32);
    }
    return s + String.fromCharCode(value + 63);
  };
  for (const [lat, lng] of points) {
    const ilat = Math.round(lat * 1e6);
    const ilng = Math.round(lng * 1e6);
    out += chunk(ilat - lastLat) + chunk(ilng - lastLng);
    lastLat = ilat;
    lastLng = ilng;
  }
  return out;
}

function makeRoutes(count, stopsEach, { straight = [] } = {}) {
  const d = DEPOT.location;
  const routes = [];
  for (let r = 0; r < count; r++) {
    const angle = (2 * Math.PI * r) / count;
    const stops = [];
    for (let i = 0; i < stopsEach + (r % 3); i++) {
      const dist = 0.02 + 0.012 * i;
      const a = angle + (i % 2 ? 0.08 : -0.08);
      const arrival = 9 * H + r * 300 + i * 20 * 60;
      const windowed = i % 3 === 0;
      stops.push({
        id: randomUUID(), sequence: i + 1, orderId: randomUUID(), externalRef: `AWB${2000 + r * 50 + i}`,
        customerName: CUSTOMERS[(r + i) % CUSTOMERS.length], area: AREAS[(r + i) % AREAS.length],
        location: { lat: d.lat + dist * Math.sin(a), lng: d.lng + dist * Math.cos(a) },
        plannedArrivalS: arrival, plannedDepartureS: arrival + 300,
        timeWindowStartS: windowed ? Math.floor(arrival / H) * H : null,
        timeWindowEndS: windowed ? Math.floor(arrival / H) * H + 2 * H : null,
        demand: 1 + (i % 3), lateS: 0, lateness: null,
      });
    }
    const pts = [[d.lat, d.lng], ...stops.map((s) => [s.location.lat, s.location.lng]), [d.lat, d.lng]];
    const start = 8 * H + 30 * 60 + r * 300;
    const end = stops[stops.length - 1].plannedDepartureS + 40 * 60;
    routes.push({
      id: randomUUID(),
      vehicle: { id: randomUUID(), registrationNumber: `DL-1LC-${4500 + r}`, vehicleType: "Tata Ace" },
      capacity: 40, driver: { id: randomUUID(), name: DRIVERS[r % DRIVERS.length] },
      path: encode(pts), pathSource: straight.includes(r + 1) ? "straight" : "osrm",
      plannedDistanceM: 30_000 + r * 4_100, plannedDurationS: end - start,
      plannedStartS: start, plannedEndS: end,
      load: stops.reduce((n, s) => n + s.demand, 0), stops,
      shiftEndS: 19 * H, overCapacity: 0, overShiftS: 0, locked: false,
    });
  }
  return routes;
}

function plan(date, fields) {
  return {
    id: randomUUID(), date, depot: { id: DEPOT.id, name: DEPOT.name }, depotLocation: DEPOT.location,
    name: null, status: "draft", error: null, orders: 0, routes: 0, served: 0, unserved: 0,
    totalDistanceM: null, totalDurationS: null, matrixSource: null, warnings: [], optimizedAt: null,
    createdAt: new Date().toISOString(), baselineDistanceM: null, baselineServed: null,
    baselineVehicles: null, savings: null,
    costPerKmPaise: 800, costPerVehicleDayPaise: 180000, routesDetail: [], unservedOrders: [], latestJob: null,
    version: 1, optimizedDistanceM: null, manualEditsDistanceM: null, lateGraceMinutes: 5,
    violations: { lateStops: 0, graceStops: 0, overCapacityRoutes: 0, overShiftRoutes: 0 },
    lastChange: null, undo: { possible: false, message: "Nothing to undo" }, publishedAt: null,
    publishedBy: null, ...fields,
  };
}

function withRoutes(p, routes, unservedOrders = []) {
  const served = routes.reduce((n, r) => n + r.stops.length, 0);
  Object.assign(p, {
    status: "ready", routesDetail: routes, unservedOrders, routes: routes.length, served,
    unserved: unservedOrders.length, orders: served + unservedOrders.length,
    totalDistanceM: routes.reduce((n, r) => n + r.plannedDistanceM, 0),
    totalDurationS: routes.reduce((n, r) => n + r.plannedDurationS, 0),
    matrixSource: "osrm", optimizedAt: new Date().toISOString(),
  });
  Object.assign(p, { optimizedDistanceM: p.totalDistanceM, manualEditsDistanceM: 0, version: 2 });
  return p;
}

const ready = withRoutes(
  plan("2030-01-15", {
    warnings: [
      { code: "far_from_road", level: "info", message: "2 pins are more than 500 m from a road" },
      { code: "approximate_lines", level: "high", message: "Approximate route lines (road data unavailable)" },
    ],
  }),
  makeRoutes(12, 5, { straight: [3] }),
  [
    { orderId: randomUUID(), externalRef: "AWB9001", reason: "outside_shifts", customerName: "Meena Iyer",
      area: "Dwarka", location: { lat: 28.5921, lng: 77.046 } },
    { orderId: randomUUID(), externalRef: "AWB9002", reason: "no_location", customerName: "Harish Joshi",
      area: "", location: null },
  ],
);
// Long names and addresses on R1: times must stay visible, names wrap or truncate.
{
  const r1 = ready.routesDetail[0];
  r1.driver.name = "Venkataraghavan Subramaniam Iyer";
  r1.vehicle.vehicleType = "Ashok Leyland Dost+ Strong (refrigerated)";
  Object.assign(r1.stops[0], { customerName: "Shri Bhagwan Das Memorial Charitable Trust Hospital",
    area: "Plot 14, Institutional Area, Sector 44, Near Huda City Centre Metro, Gurugram" });
}
ready.baselineDistanceM = Math.round(ready.totalDistanceM * 1.52);
ready.baselineServed = ready.served - 2;
ready.baselineVehicles = ready.routes + 1;
{
  const saved = ready.baselineDistanceM - ready.totalDistanceM;
  ready.savings = { baselineDistanceM: ready.baselineDistanceM, distanceM: saved,
    percent: Math.round((1000 * saved) / ready.baselineDistanceM) / 10,
    rupeesPaise: Math.round((saved / 1000) * 800) + 180000, extraStops: 2, vansSaved: 1 };
}

const unfair = withRoutes(plan("2030-01-17", {}), makeRoutes(3, 4));
unfair.baselineDistanceM = unfair.totalDistanceM + 20_000;
unfair.baselineServed = unfair.served + 2;
unfair.baselineVehicles = 3;

const PLANS = [ready, plan("2030-01-16", { orders: 18 }), unfair];
const JOBS = new Map(); // id -> { job, planId }
const STEPS = [["running", "matrix", 0.1], ["running", "solving", 0.4], ["running", "paths", 0.93]];

const summary = ({ routesDetail, unservedOrders, latestJob, ...s }) => s;
const fail = (status, code, message) => [status, { error: { code, message, requestId: "mock" } }];

/** Handles /v1/plans* and /v1/jobs/*. Returns [status, body] or null if not ours. */
export function plansApi(method, url, body, role) {
  const parts = url.pathname.split("/").filter(Boolean);
  if (parts[0] !== "v1" || !["plans", "jobs"].includes(parts[1])) return null;
  if (!role) return fail(401, "unauthorized", "Sign in");
  if (role === "driver") return fail(403, "forbidden", "your role can't do this");

  if (parts[1] === "jobs") {
    const entry = JOBS.get(parts[2]);
    if (!entry) return fail(404, "not_found", "job not found");
    const { job } = entry;
    // Each poll moves the job one stage on.
    const step = STEPS[entry.polls++];
    if (step) {
      [job.status, job.stage, job.progress] = step;
    } else if (job.status !== "done") {
      const p = PLANS.find((x) => x.id === entry.planId);
      const added = p.optimizedAt ? 0 : 2;
      withRoutes(p, makeRoutes(4, 4));
      Object.assign(job, { status: "done", stage: null, progress: 1, finishedAt: new Date().toISOString(),
        result: { ordersAdded: added, orders: p.orders, routes: p.routes, planned: p.served, unserved: 0 } });
      p.latestJob = job;
    }
    return [200, job];
  }

  if (method === "GET" && !parts[2]) {
    const date = url.searchParams.get("date");
    if (date >= "2040-01-01" && !PLANS.some((p) => p.date === date)) {
      PLANS.push(plan(date, { orders: 18 }));
    }
    return [200, PLANS.filter((p) => !date || p.date === date).map(summary)];
  }
  if (method === "POST" && !parts[2]) {
    const p = plan(body.date, { orders: 0 });
    PLANS.unshift(p);
    return [201, p];
  }
  const p = PLANS.find((x) => x.id === parts[2]);
  if (!p) return fail(404, "not_found", "plan not found");
  if (method === "GET") return [200, p];
  if (method === "POST" && parts[3] === "optimize") {
    if (p.latestJob && ["queued", "running"].includes(p.latestJob.status)) {
      return fail(409, "conflict", "This plan is already being optimized");
    }
    const job = { id: randomUUID(), kind: "optimize_plan", planId: p.id, status: "queued", stage: null,
      progress: 0, result: null, error: null, createdAt: new Date().toISOString(), startedAt: null,
      finishedAt: null };
    JOBS.set(job.id, { job, planId: p.id, polls: 0 });
    p.latestJob = job;
    return [202, job];
  }
  return fail(405, "method_not_allowed", "not allowed");
}
