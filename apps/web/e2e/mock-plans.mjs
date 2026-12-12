// Plans and optimize jobs for the mock API (#13). In memory, shared by every test in a run.
//   2030-01-15  Okhla Hub: a ready plan, 12 routes (R11+ dashed, R3 an approximate line),
//               warnings, 2 unserved orders, and km / ₹ saved, 2 more stops and 1 van fewer
//               than the baseline.
//   2030-01-16  Okhla Hub: a draft with 18 orders; Optimize runs a job that moves through its
//               stages one poll at a time, then the plan has 4 routes.
//   2030-01-17  Okhla Hub: ready, 3 routes, the plan served fewer stops than the baseline
//               (no savings shown).
//   2030-01-18  Okhla Hub: ready, 3 routes, R1 116 km with a long registration, R2 249 km.
//   2040+       any date gets its own Okhla draft (18 orders) on first look, so parallel tests
//               can each optimize one.
//   2050+       any date gets its own ready plan to edit and publish (#14): 3 routes, R2 full to
//               capacity, 2 unserved orders with pins. Each test picks a random date.
//   2020        any date gets a ready plan dated in the past (publishing is blocked).
// Edits recalculate the changed routes in a simple way (straight legs at 25 km/h, 5 min per
// stop), so lateness and capacity follow the same rules as the API.
import { randomUUID } from "node:crypto";

import { DEPOTS, seedDrivers } from "./mock-fleet.mjs";

const H = 3600;
const DEPOT = DEPOTS[0];
const DRIVERS = ["Ravi Kumar", "Suresh Yadav", "Imran Khan", "Amit Sharma", "Deepak Singh", "Mohd. Arif",
  "Vikram Chauhan", "Sunil Rawat", "Pooja Verma", "Karan Mehta", "Neeraj Tomar", "Ajay Bisht", "Rakesh Tiwari",
  "Sanjay Gupta"].map((name, i) => ({ id: `00000000-0000-4000-8000-0000000d00${i.toString(16).padStart(2, "0")}`, name }));
seedDrivers(DRIVERS);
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
        status: "pending", completedAt: null, failureReason: null, syncedLate: false, hasPhoto: false, codeStatus: null,
        photoDeleted: false, codAmountPaise: 0, codCollectedPaise: null, note: null,
      });
    }
    const pts = [[d.lat, d.lng], ...stops.map((s) => [s.location.lat, s.location.lng]), [d.lat, d.lng]];
    const start = 8 * H + 30 * 60 + r * 300;
    const end = stops[stops.length - 1].plannedDepartureS + 40 * 60;
    routes.push({
      id: randomUUID(),
      vehicle: { id: randomUUID(), registrationNumber: `DL-1LC-${4500 + r}`, vehicleType: "Tata Ace" },
      capacity: 40, driver: { ...DRIVERS[r % 12] },
      path: encode(pts), pathSource: straight.includes(r + 1) ? "straight" : "osrm",
      plannedDistanceM: 30_000 + r * 4_100, plannedDurationS: end - start,
      plannedStartS: start, plannedEndS: end,
      load: stops.reduce((n, s) => n + s.demand, 0), stops,
      shiftEndS: 19 * H, overCapacity: 0, overShiftS: 0, locked: false,
      status: "planned", startedAt: null, done: 0, notAttempted: 0,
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
    costPerKmPaise: 800, costPerVehicleDayPaise: 180000, routesDetail: [], unservedOrders: [], latestJob: null, started: false,
    version: 1, optimizedDistanceM: null, manualEditsDistanceM: null, lateGraceMinutes: 5,
    violations: { lateStops: 0, graceStops: 0, overCapacityRoutes: 0, overShiftRoutes: 0 },
    lastChange: null, undo: { possible: false, message: "Nothing to undo" }, publishedAt: null,
    publishedBy: null, demoKind: null, viewOnly: false, ...fields,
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

// Long routes: 3-digit km beside a long registration must show in full ("116 km", not "116 k...").
const long = withRoutes(plan("2030-01-18", {}), makeRoutes(3, 4));
Object.assign(long.routesDetail[0], { plannedDistanceM: 116_400 });
Object.assign(long.routesDetail[0].vehicle, { registrationNumber: "HR-55AB-1234-TEMPORARY-PERMIT" });
Object.assign(long.routesDetail[1], { plannedDistanceM: 248_900 });

// Pinned orders that can go on a route; ORDERS keeps what a stop needs once it's off a route.
const ORDERS = new Map(); // orderId -> { demand, timeWindowStartS, timeWindowEndS }

function unservedOrder(ref, name, area, dLat, dLng, demand = 2) {
  const orderId = randomUUID();
  ORDERS.set(orderId, { demand, timeWindowStartS: null, timeWindowEndS: null });
  return { orderId, externalRef: ref, reason: "no_room", customerName: name, area,
    location: { lat: DEPOT.location.lat + dLat, lng: DEPOT.location.lng + dLng } };
}

/** A fresh plan to edit: 3 routes (4, 5 and 6 stops), R2 full, 2 unserved orders. */
/** The demo org's live plan for today (kept apart from PLANS: other users never see it). Two of
 * its five routes are on the road, with stops delivered, failed and cash collected. */
const DEMO_LIVE = new Map();
function demoLive(date) {
  const id = `live-${date}`;
  if (!DEMO_LIVE.has(id)) {
    const p = withRoutes(plan(date, { id, demoKind: "live" }), makeRoutes(5, 8), []);
    for (const r of p.routesDetail) recalc(r, p.lateGraceMinutes);
    totals(p);
    const now = new Date().toISOString();
    for (const r of p.routesDetail.slice(0, 2)) {
      Object.assign(r, { status: "in_progress", startedAt: now, done: 3 });
      r.stops.forEach((st, i) => {
        st.codAmountPaise = i % 2 ? 0 : 125_000;
        if (i < 3) {
          Object.assign(st, { status: i === 1 ? "failed" : "delivered", completedAt: now, arrivedAt: now });
          if (i === 1) st.failureReason = "customer_not_available";
          else st.codCollectedPaise = st.codAmountPaise;
        }
      });
    }
    Object.assign(p, { status: "published", publishedAt: now, started: true,
      publishedBy: { id: "user-demo", name: "Demo Admin" } });
    DEMO_LIVE.set(id, p);
  }
  return DEMO_LIVE.get(id);
}

function editable(date) {
  const p = withRoutes(plan(date, {}), makeRoutes(3, 4), [
    unservedOrder("AWB9101", "Kavita Rao", "Sarita Vihar", -0.012, 0.018),
    unservedOrder("AWB9102", "Arjun Malik", "Jasola", 0.006, 0.024),
  ]);
  // Times and km from the same sums edits use, so only an edit changes "manual edits".
  for (const r of p.routesDetail) {
    recalc(r, p.lateGraceMinutes);
    r.locked = false;
  }
  totals(p);
  Object.assign(p, { optimizedDistanceM: p.totalDistanceM, manualEditsDistanceM: 0 });
  const r2 = p.routesDetail[1];
  r2.capacity = r2.load;
  return p;
}

const PLANS = [ready, plan("2030-01-16", { orders: 18 }), unfair, long];
const JOBS = new Map(); // id -> { job, planId, polls, user }
const EVENTS = new Map(); // planId -> [{ kind, version, user, at, undone, before }]
const STEPS = [["running", "matrix", 0.1], ["running", "solving", 0.4], ["running", "paths", 0.93]];

const summary = ({ routesDetail, unservedOrders, latestJob, ...s }) => s;
const fail = (status, code, message, details) => [
  status, { error: { code, message, requestId: "mock", ...(details ? { details } : {}) } },
];
const clone = (x) => JSON.parse(JSON.stringify(x));
const hhmm = (iso) => new Intl.DateTimeFormat("en-GB", { timeZone: "Asia/Kolkata", hour: "2-digit",
  minute: "2-digit", hourCycle: "h23" }).format(new Date(iso));
const todayIST = () => new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Kolkata" }).format(new Date());

// --- Recalculation -------------------------------------------------------------------

const SERVICE_S = 300;
const SPEED_MS = 25_000 / 3600;

function metres(a, b) {
  const rad = Math.PI / 180;
  const x = (b.lng - a.lng) * rad * Math.cos(((a.lat + b.lat) / 2) * rad);
  const y = (b.lat - a.lat) * rad;
  return Math.round(Math.sqrt(x * x + y * y) * 6_371_000 * 1.3);
}

function lateness(lateS, graceMinutes) {
  if (lateS <= 0) return null;
  return lateS <= graceMinutes * 60 ? "grace" : "late";
}

/** New times, km, load and line for an edited route (vans wait for a window to open). */
function recalc(route, graceMinutes) {
  const depot = DEPOT.location;
  let t = route.plannedStartS;
  let at = depot;
  let dist = 0;
  route.stops = route.stops.map((s, i) => {
    const leg = metres(at, s.location ?? at);
    dist += leg;
    t += Math.round(leg / SPEED_MS);
    if (s.timeWindowStartS !== null && t < s.timeWindowStartS) t = s.timeWindowStartS;
    const lateS = s.timeWindowEndS === null ? 0 : Math.max(0, t - s.timeWindowEndS);
    const out = { ...s, id: s.id.startsWith("pending-") ? randomUUID() : s.id, sequence: i + 1,
      plannedArrivalS: t, plannedDepartureS: t + SERVICE_S, lateS, lateness: lateness(lateS, graceMinutes) };
    t += SERVICE_S;
    at = s.location ?? at;
    return out;
  });
  dist += metres(at, depot);
  t += Math.round(metres(at, depot) / SPEED_MS);
  const pts = [depot, ...route.stops.map((s) => s.location).filter(Boolean), depot].map((l) => [l.lat, l.lng]);
  route.load = route.stops.reduce((n, s) => n + s.demand, 0);
  Object.assign(route, {
    plannedDistanceM: dist, plannedEndS: t, plannedDurationS: t - route.plannedStartS, path: encode(pts),
    overCapacity: Math.max(0, route.load - route.capacity), overShiftS: Math.max(0, t - route.shiftEndS),
    locked: true,
  });
}

function totals(p) {
  const routes = p.routesDetail;
  const all = routes.flatMap((r) => r.stops);
  Object.assign(p, {
    routes: routes.length, served: all.length, unserved: p.unservedOrders.length,
    totalDistanceM: routes.reduce((n, r) => n + r.plannedDistanceM, 0),
    totalDurationS: routes.reduce((n, r) => n + r.plannedDurationS, 0),
    violations: {
      lateStops: all.filter((s) => s.lateness === "late").length,
      graceStops: all.filter((s) => s.lateness === "grace").length,
      overCapacityRoutes: routes.filter((r) => r.overCapacity > 0).length,
      overShiftRoutes: routes.filter((r) => r.overShiftS > 0).length,
    },
  });
  p.manualEditsDistanceM = p.optimizedDistanceM === null ? null : p.totalDistanceM - p.optimizedDistanceM;
}

// --- Versions, events, undo ----------------------------------------------------------

/** Bump the version and record what happened (as plan_events does). */
function record(p, user, kind, before = null) {
  p.version += 1;
  const at = new Date().toISOString();
  const list = EVENTS.get(p.id) ?? [];
  list.push({ kind, version: p.version, user, at, undone: false, before });
  EVENTS.set(p.id, list);
  p.lastChange = { kind, by: user ? { id: user.id, name: user.name } : null, at };
}

/** The edit an undo would reverse: the latest one not undone since the last optimize. */
function latestEdit(p) {
  const list = EVENTS.get(p.id) ?? [];
  for (let i = list.length - 1; i >= 0; i--) {
    const e = list[i];
    if (["optimize", "publish"].includes(e.kind)) return null;
    if (e.kind === "edit" && !e.undone) return e;
  }
  return null;
}

function undoState(p, user) {
  const e = latestEdit(p);
  if (p.status !== "ready" || !e) return { possible: false, message: "Nothing to undo" };
  if (e.user?.id !== user?.id) {
    return { possible: false, message: `Latest change was by ${e.user?.name ?? "someone else"} — you can't undo it` };
  }
  return { possible: true, message: null };
}

/** The plan as this user sees it (undo is per user). */
const view = (p, user) => ({ ...p, undo: undoState(p, user) });

function stale(p, version) {
  if (version === p.version) return null;
  const last = (EVENTS.get(p.id) ?? []).at(-1);
  const message = last
    ? `${last.user?.name ?? "The optimizer"} changed this plan at ${hhmm(last.at)}. Reload to see the latest version.`
    : "This plan has changed. Reload to see the latest version.";
  return fail(409, "plan_changed", message);
}

function notEditable(p) {
  if (p.status === "published") return fail(409, "conflict", "This plan is published and can't be edited");
  if (p.status !== "ready") return fail(409, "conflict", "Optimize the plan before editing it");
  return null;
}

// --- Edits ---------------------------------------------------------------------------

function move(p, { orderId, toRouteId, toIndex }) {
  const from = p.routesDetail.find((r) => r.stops.some((s) => s.orderId === orderId));
  const waiting = p.unservedOrders.find((u) => u.orderId === orderId);
  if (!from && !waiting) return fail(404, "not_found", "order not found in this plan");
  const to = toRouteId === null ? null : p.routesDetail.find((r) => r.id === toRouteId);
  if (toRouteId !== null && !to) return fail(404, "not_found", "route not found in this plan");
  let stop;
  if (from) {
    stop = from.stops.find((s) => s.orderId === orderId);
    from.stops = from.stops.filter((s) => s.orderId !== orderId);
    ORDERS.set(orderId, { demand: stop.demand, timeWindowStartS: stop.timeWindowStartS,
      timeWindowEndS: stop.timeWindowEndS });
  } else {
    if (!waiting.location) return fail(409, "conflict", "This order has no pin. Fix it on the Orders page first");
    const o = ORDERS.get(orderId) ?? { demand: 1, timeWindowStartS: null, timeWindowEndS: null };
    stop = { id: `pending-${orderId}`, sequence: 0, orderId, externalRef: waiting.externalRef,
      customerName: waiting.customerName, area: waiting.area, location: waiting.location,
      plannedArrivalS: null, plannedDepartureS: null, ...o, lateS: 0, lateness: null,
      status: "pending", completedAt: null, failureReason: null, syncedLate: false, hasPhoto: false, codeStatus: null,
        photoDeleted: false, codAmountPaise: 0, codCollectedPaise: null, note: null };
    p.unservedOrders = p.unservedOrders.filter((u) => u.orderId !== orderId);
  }
  if (to) {
    to.stops.splice(Math.min(toIndex, to.stops.length), 0, stop);
  } else {
    p.unservedOrders.push({ orderId, externalRef: stop.externalRef, reason: "removed",
      customerName: stop.customerName, area: stop.area, location: stop.location });
  }
  for (const r of new Set([from, to].filter(Boolean))) recalc(r, p.lateGraceMinutes);
  totals(p);
  return null;
}

// --- Publish -------------------------------------------------------------------------

const issue = (type, message, routeId) => ({ loc: routeId ? ["routes", routeId] : ["plan"], message, type });

function blocks(p) {
  const out = [];
  if (p.date < todayIST()) {
    const day = new Intl.DateTimeFormat("en-GB", { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" })
      .format(new Date(`${p.date}T00:00:00Z`)).replace(",", "");
    out.push(issue("past_date", `This plan is for ${day}, which has passed. Plan today's orders in a new plan.`));
  }
  const seen = new Map();
  for (const r of p.routesDetail) {
    if (!r.stops.length) continue;
    const reg = r.vehicle.registrationNumber;
    if (!r.driver) {
      out.push(issue("no_driver", `${reg} has no driver`, r.id));
      continue;
    }
    if (seen.has(r.driver.id)) {
      out.push(issue("driver_twice", `${r.driver.name} is on ${seen.get(r.driver.id)} and ${reg}`, r.id));
    }
    seen.set(r.driver.id, reg);
  }
  return out;
}

function violations(p) {
  const out = [];
  for (const r of p.routesDetail) {
    const reg = r.vehicle.registrationNumber;
    for (const s of r.stops) {
      if (s.lateness === "late") out.push(issue("late", `${s.externalRef} on ${reg}: ${Math.ceil(s.lateS / 60)} min late`, r.id));
    }
    if (r.overCapacity > 0) out.push(issue("over_capacity", `${reg}: ${r.load} / ${r.capacity} units`, r.id));
    if (r.overShiftS > 0) {
      out.push(issue("over_shift", `${reg}: back ${Math.ceil(r.overShiftS / 60)} min after the shift ends`, r.id));
    }
  }
  return out;
}

function publish(p, user, accept) {
  if (p.status === "published") return fail(409, "conflict", "This plan is already published");
  const notReady = notEditable(p);
  if (notReady) return notReady;
  const problems = blocks(p);
  if (problems.length) {
    const n = problems.length;
    return fail(409, "cannot_publish", `This plan can't be published yet: ${n} ${n === 1 ? "problem" : "problems"}`,
      problems);
  }
  const found = violations(p);
  if (found.length && !accept) {
    const n = found.length;
    return fail(409, "has_violations", `${n} ${n === 1 ? "warning" : "warnings"}: publish anyway?`, found);
  }
  // Empty routes are dropped; unserved orders go back to pending (off the plan).
  p.routesDetail = p.routesDetail.filter((r) => r.stops.length);
  p.unservedOrders = [];
  totals(p);
  Object.assign(p, { status: "published", publishedAt: new Date().toISOString(),
    publishedBy: { id: user.id, name: user.name } });
  record(p, user, "publish");
  return null;
}

function setDriver(p, user, routeId, driverId) {
  if (!["ready", "published"].includes(p.status)) return fail(409, "conflict", "Optimize the plan before editing it");
  const route = p.routesDetail.find((r) => r.id === routeId);
  if (!route) return fail(404, "not_found", "route not found in this plan");
  const field = (message, status = 409, code = "conflict") =>
    fail(status, code, message, [{ loc: ["body", "driverId"], message, type: code }]);
  if (driverId === null) {
    if (p.status === "published") return field("A published route needs a driver");
    route.driver = null;
  } else {
    const d = DRIVERS.find((x) => x.id === driverId);
    if (!d) return field("Driver not found", 422, "validation_error");
    const other = p.routesDetail.find((r) => r.id !== routeId && r.driver?.id === driverId);
    if (other) return field(`${d.name} is already on ${other.vehicle.registrationNumber}`);
    route.driver = { ...d };
  }
  record(p, user, "driver_change");
  return null;
}

/** Handles /v1/plans* and /v1/jobs/*. Returns [status, body] or null if not ours. */
export function plansApi(method, url, body, role, user) {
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
      const version = p.version;
      withRoutes(p, makeRoutes(4, 4));
      p.version = version;
      record(p, entry.user, "optimize");
      Object.assign(job, { status: "done", stage: null, progress: 1, finishedAt: new Date().toISOString(),
        result: { ordersAdded: added, orders: p.orders, routes: p.routes, planned: p.served, unserved: 0 } });
      p.latestJob = job;
    }
    return [200, job];
  }

  if (method === "GET" && !parts[2]) {
    const date = url.searchParams.get("date");
    if (date && !PLANS.some((p) => p.date === date)) {
      if (date >= "2050-01-01" || date.startsWith("2020-")) PLANS.push(editable(date));
      else if (date >= "2040-01-01") PLANS.push(plan(date, { orders: 18 }));
    }
    const out = PLANS.filter((p) => !date || p.date === date).map(summary);
    // The demo org (#20) also has a practice plan for any date (a draft, never on the road),
    // and today a live plan on the road, so Live Ops has vans and KPIs (#86).
    if (date && user?.email === "demo-admin@demo-logistics.test") {
      if (date === todayIST()) out.push(summary(demoLive(date)));
      out.push(summary(plan(date, { id: `practice-${date}`, name: "Practice plan", demoKind: "practice" })));
    }
    return [200, out];
  }
  if (method === "POST" && !parts[2]) {
    const p = plan(body.date, { orders: 0 });
    PLANS.unshift(p);
    return [201, p];
  }
  const p = PLANS.find((x) => x.id === parts[2]) ?? DEMO_LIVE.get(parts[2]);
  if (!p) return fail(404, "not_found", "plan not found");
  if (method === "GET" && !parts[3]) return [200, view(p, user)];
  if (method === "GET" && parts[3] === "progress") return [200, progressOf(p)];
  const isPost = method === "POST" && ["optimize", "edits", "undo", "publish", "unpublish"].includes(parts[3]);
  const isDriver = method === "PUT" && parts[3] === "routes" && parts[5] === "driver";
  if (!isPost && !isDriver) return fail(405, "method_not_allowed", "not allowed");

  if (parts[3] === "optimize") {
    if (p.latestJob && ["queued", "running"].includes(p.latestJob.status)) {
      return fail(409, "conflict", "This plan is already being optimized");
    }
    if (body.version !== undefined) {
      const changed = stale(p, body.version);
      if (changed) return changed;
    }
    const job = { id: randomUUID(), kind: "optimize_plan", planId: p.id, status: "queued", stage: null,
      progress: 0, result: null, error: null, createdAt: new Date().toISOString(), startedAt: null,
      finishedAt: null };
    JOBS.set(job.id, { job, planId: p.id, polls: 0, user });
    p.latestJob = job;
    return [202, job];
  }

  const failed = stale(p, body.version) ?? change(p, parts, body, user);
  return failed ?? [200, view(p, user)];
}

/** GET /v1/plans/{id}/progress (#17): the drivers' progress only. */
function progressOf(p) {
  const stopKeys = ["id", "status", "completedAt", "failureReason", "syncedLate", "hasPhoto", "codeStatus",
    "photoDeleted", "codCollectedPaise", "note"];
  return {
    planId: p.id, version: p.version, status: p.status, started: Boolean(p.started),
    routes: p.routesDetail.map((r) => ({
      id: r.id, status: r.status, startedAt: r.startedAt, done: r.done, notAttempted: r.notAttempted,
      stops: r.stops.map((s) => Object.fromEntries(stopKeys.map((k) => [k, s[k] ?? null]))),
    })),
  };
}

/** One change to the plan (the version is already checked). Returns a failure or null. */
function change(p, parts, body, user) {
  if (parts[3] === "edits") {
    const before = clone({ routesDetail: p.routesDetail, unservedOrders: p.unservedOrders });
    const failed = notEditable(p) ?? move(p, body);
    if (!failed) record(p, user, "edit", before);
    return failed;
  }
  if (parts[3] === "undo") {
    const state = undoState(p, user);
    const failed = notEditable(p) ?? (state.possible ? null : fail(409, "cannot_undo", state.message));
    if (failed) return failed;
    const e = latestEdit(p);
    e.undone = true;
    Object.assign(p, clone(e.before));
    totals(p);
    record(p, user, "undo");
    return null;
  }
  if (parts[3] === "publish") return publish(p, user, body.acceptViolations === true);
  if (parts[3] === "unpublish") {
    if (p.status !== "published") return fail(409, "conflict", "This plan isn't published");
    Object.assign(p, { status: "ready", publishedAt: null, publishedBy: null });
    record(p, user, "unpublish");
    return null;
  }
  return setDriver(p, user, parts[4], body.driverId);
}
