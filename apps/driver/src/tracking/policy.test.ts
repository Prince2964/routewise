import { distanceM, type Fix, gpsIntervalMs, keep } from "./policy";

const T0 = Date.UTC(2026, 10, 26, 4, 0, 0);
/** About 111 m per 0.001° of latitude. */
function fix(s: number, northM = 0): Fix {
  return { time: T0 + s * 1000, lat: 28.5 + northM / 111_195, lng: 77.2, accuracyM: 10, speedMps: null, headingDeg: null };
}

test("distance: about right for a few hundred meters", () => {
  expect(distanceM(fix(0), fix(0, 300))).toBeCloseTo(300, 0);
});

test("the first fix is always kept", () => {
  expect(keep(null, fix(0), 0.9)).toBe(true);
});

test("moving: every 10 s or 50 m, whichever comes later", () => {
  const last = fix(0);
  expect(keep(last, fix(9, 200), 0.9)).toBe(false); // far, but too soon
  expect(keep(last, fix(10, 49), 0.9)).toBe(false); // long enough, but hasn't moved 50 m
  expect(keep(last, fix(10, 51), 0.9)).toBe(true);
});

test("parked: one a minute", () => {
  const last = fix(0);
  expect(keep(last, fix(59, 5), 0.9)).toBe(false);
  expect(keep(last, fix(60, 5), 0.9)).toBe(true);
});

test("low battery: at most one a minute; very low: every 2 minutes", () => {
  const last = fix(0);
  expect(keep(last, fix(30, 500), 0.19)).toBe(false);
  expect(keep(last, fix(60, 500), 0.19)).toBe(true);
  expect(keep(last, fix(119, 500), 0.09)).toBe(false);
  expect(keep(last, fix(120, 0), 0.09)).toBe(true);
  // Unknown battery: the normal rules.
  expect(keep(last, fix(10, 60), null)).toBe(true);
});

test("an older or repeated fix is never kept", () => {
  expect(keep(fix(100), fix(100, 500), 0.9)).toBe(false);
  expect(keep(fix(100), fix(40, 500), 0.9)).toBe(false);
});

test("how often the GPS is asked follows the battery", () => {
  expect(gpsIntervalMs(0.8)).toBe(10_000);
  expect(gpsIntervalMs(null)).toBe(10_000);
  expect(gpsIntervalMs(0.15)).toBe(60_000);
  expect(gpsIntervalMs(0.05)).toBe(120_000);
});
