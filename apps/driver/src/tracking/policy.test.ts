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

/** Runs fixes (seconds, meters north) through `keep` and returns the gaps between kept pings. */
function keptGaps(fixes: [number, number][], battery = 0.9): number[] {
  let last: Fix | null = null;
  const gaps: number[] = [];
  for (const [s, m] of fixes) {
    const f = fix(s, m);
    if (!keep(last, f, battery)) continue;
    if (last) gaps.push((f.time - last.time) / 1000);
    last = f;
  }
  return gaps;
}

/** A fix every `everyS` seconds for `forS` seconds, `north(s)` meters from the start. */
function trip(forS: number, everyS: number, north: (s: number) => number): [number, number][] {
  const out: [number, number][] = [];
  for (let s = 0; s <= forS; s += everyS) out.push([s, north(s)]);
  return out;
}

test("trip: an auto ride at 6 m/s gives a ping every 10 s", () => {
  const gaps = keptGaps(trip(300, 10, (s) => 6 * s));
  expect(gaps).toHaveLength(30);
  expect(new Set(gaps)).toEqual(new Set([10]));
});

test("trip: a walk at 1.4 m/s gives a ping every 50 m (every 40 s with fixes 10 s apart)", () => {
  const gaps = keptGaps(trip(600, 10, (s) => 1.4 * s));
  expect(new Set(gaps)).toEqual(new Set([40]));
});

test("trip: pacing within 20 m stays parked; late fixes make gaps of 60 to 80 s", () => {
  // Screen off: Android delivers fixes every 10 to 20 s, not exactly every 10 s.
  const fixes: [number, number][] = [];
  for (let s = 0, i = 0; s <= 1500; s += [10, 13, 17, 20][i % 4], i++) fixes.push([s, (i * 7) % 20]);
  const gaps = keptGaps(fixes);
  expect(gaps.length).toBeGreaterThan(15);
  for (const g of gaps) {
    expect(g).toBeGreaterThanOrEqual(60);
    expect(g).toBeLessThanOrEqual(80);
  }
});

test("trip: stopping mid-ride drops to one a minute, moving again goes back to 10 s", () => {
  // Ride 2 minutes at 6 m/s, wait 3 minutes, ride 2 more.
  const north = (s: number) => (s <= 120 ? 6 * s : s <= 300 ? 720 : 720 + 6 * (s - 300));
  const gaps = keptGaps(trip(420, 10, north));
  expect(gaps).toEqual([...Array(12).fill(10), 60, 60, 60, ...Array(12).fill(10)]);
});

test("how often the GPS is asked follows the battery", () => {
  expect(gpsIntervalMs(0.8)).toBe(10_000);
  expect(gpsIntervalMs(null)).toBe(10_000);
  expect(gpsIntervalMs(0.15)).toBe(60_000);
  expect(gpsIntervalMs(0.05)).toBe(120_000);
});
