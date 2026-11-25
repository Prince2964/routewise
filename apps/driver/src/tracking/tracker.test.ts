/**
 * The tracker (#17): starting and stopping the location service, which fixes become pings,
 * and sending the buffer (throttled, in batches, kept offline, dropped when refused).
 */
import type { PingBatchIn } from "@routewise/shared";

import { ApiRequestError } from "../api/client";
import { memoryPingBuffer } from "./buffer";
import { type RawLocation, SEND_EVERY_MS, Tracker } from "./tracker";

const T0 = Date.UTC(2026, 10, 26, 4, 0, 0);

function fakeLocation() {
  type Fake = { started: boolean; fail: Error | null } & Record<string, unknown>;
  const loc: Fake & { intervals?: number[]; start: jest.Mock; stop: jest.Mock; isStarted: jest.Mock } = {
    started: false,
    intervals: [] as number[],
    fail: null as Error | null,
    start: jest.fn(async ({ intervalMs }: { intervalMs: number }) => {
      if (loc.fail) throw loc.fail;
      loc.started = true;
      loc.intervals!.push(intervalMs);
    }),
    stop: jest.fn(async () => void (loc.started = false)),
    isStarted: jest.fn(async () => loc.started),
  };
  return loc;
}

function setup({ battery = 0.8 as number | null } = {}) {
  const clock = { now: T0 };
  const buffer = memoryPingBuffer();
  const location = fakeLocation();
  const power = { level: battery };
  const sent: PingBatchIn[] = [];
  const server = { fail: null as unknown };
  const post = jest.fn(async (_path: string, body: unknown) => {
    if (server.fail) throw server.fail;
    sent.push(body as PingBatchIn);
    return {};
  });
  const allowNotifications = jest.fn(async () => undefined);
  const tracker = new Tracker({
    buffer,
    location,
    battery: async () => power.level,
    allowNotifications,
    uuid: () => "1234-uuid",
    now: () => clock.now,
  });
  tracker.setSession({ userId: "u1", post });
  return { tracker, clock, buffer, location, power, sent, server, post, allowNotifications };
}

/** A fix `s` seconds after T0, `northM` meters north of the depot. */
function at(s: number, northM: number, extra: Partial<RawLocation["coords"]> = {}): RawLocation {
  return {
    timestamp: T0 + s * 1000,
    coords: { latitude: 28.5 + northM / 111_195, longitude: 77.2, accuracy: 12, speed: 8, heading: 90, ...extra },
  };
}

test("ensure starts the service once, at the battery's rate, after asking to show its notification", async () => {
  const t = setup();
  await t.tracker.ensure("u1", "r1");
  await t.tracker.ensure("u1", "r1");
  expect(t.location.start).toHaveBeenCalledTimes(1);
  expect(t.location.intervals).toEqual([10_000]);
  expect(t.allowNotifications).toHaveBeenCalled();
  // Back in the app with a low battery: the GPS is asked less often.
  t.power.level = 0.15;
  await t.tracker.ensure("u1", "r1");
  expect(t.location.intervals).toEqual([10_000, 60_000]);
});

test("ensure restarts the service if Android stopped it", async () => {
  const t = setup();
  await t.tracker.ensure("u1", "r1");
  t.location.started = false;
  await t.tracker.ensure("u1", "r1");
  expect(t.location.start).toHaveBeenCalledTimes(2);
});

test("ensure fails when the service can't start (no permission)", async () => {
  const t = setup();
  t.location.fail = new Error("Not authorized");
  await expect(t.tracker.ensure("u1", "r1")).rejects.toThrow("Not authorized");
});

test("fixes the policy keeps are buffered as pings and sent with the route and device", async () => {
  const t = setup();
  await t.tracker.ensure("u1", "r1");
  t.clock.now = T0 + 1_000;
  await t.tracker.onLocations([at(0, 0, { speed: -1, heading: -1 }), at(5, 100), at(10, 40)]);
  // 0 s kept and sent at once; 5 s too soon; 10 s only 40 m on: parked, wait for a minute.
  expect(t.sent).toHaveLength(1);
  expect(t.sent[0]).toEqual({
    deviceId: "app-1234-uuid",
    routeId: "r1",
    pings: [
      {
        time: new Date(T0).toISOString(), lat: 28.5, lng: 77.2, accuracyM: 12,
        speedMps: null, headingDeg: null, batteryPct: 80, // Android's -1 means "unknown"
      }, // prettier-ignore
    ],
  });
  expect(t.buffer.rows).toHaveLength(0);
});

test("sending is at most every 10 s; the rest waits in the buffer", async () => {
  const t = setup();
  await t.tracker.ensure("u1", "r1");
  await t.tracker.onLocations([at(0, 0)]);
  t.clock.now += 5_000;
  await t.tracker.onLocations([at(10, 100)]);
  expect(t.sent).toHaveLength(1);
  expect(t.buffer.rows).toHaveLength(1);
  t.clock.now += SEND_EVERY_MS;
  await t.tracker.onLocations([at(20, 200)]);
  expect(t.sent).toHaveLength(2);
  expect(t.sent[1].pings.map((p) => p.time)).toEqual([at(10, 0), at(20, 0)].map((l) => new Date(l.timestamp).toISOString()));
});

test("offline: pings pile up and go later, oldest first, in batches of 500", async () => {
  const t = setup();
  await t.tracker.ensure("u1", "r1");
  t.server.fail = new ApiRequestError(0, "network", "offline");
  for (let i = 0; i < 520; i++) {
    t.clock.now = T0 + i * 10_000;
    await t.tracker.onLocations([at(i * 10, i * 60)]);
  }
  expect(t.sent).toHaveLength(0);
  expect(t.buffer.rows).toHaveLength(520);
  t.server.fail = null;
  t.clock.now += SEND_EVERY_MS;
  await t.tracker.send();
  expect(t.sent.map((b) => b.pings.length)).toEqual([500, 20]);
  expect(t.sent[0].pings[0].time).toBe(new Date(T0).toISOString());
  expect(t.buffer.rows).toHaveLength(0);
});

test("a server error or an expired login keeps the pings; another refusal drops that batch", async () => {
  const t = setup();
  await t.tracker.ensure("u1", "r1");
  for (const [fail, kept] of [
    [new ApiRequestError(503, "unavailable", "x"), 1],
    [new ApiRequestError(429, "rate_limited", "x"), 1],
    [new ApiRequestError(401, "session_expired", "x"), 1],
    [new Error("socket hang up"), 1],
    [new ApiRequestError(422, "validation_error", "x"), 0],
  ] as const) {
    await t.buffer.remove(t.buffer.rows.map((r) => r.seq));
    t.server.fail = fail;
    t.clock.now += 120_000;
    await t.tracker.onLocations([at((t.clock.now - T0) / 1000, 0)]);
    expect(t.buffer.rows).toHaveLength(kept);
  }
});

test("without a session (app closed by Android), pings are saved and wait", async () => {
  const t = setup();
  await t.tracker.ensure("u1", "r1");
  t.tracker.setSession(null);
  await t.tracker.onLocations([at(0, 0)]);
  expect(t.post).not.toHaveBeenCalled();
  expect(t.buffer.rows).toHaveLength(1);
});

test("nothing is recorded when no route is being tracked", async () => {
  const t = setup();
  await t.tracker.onLocations([at(0, 0)]);
  expect(t.buffer.rows).toHaveLength(0);
});

test("stop: the service stops, nothing more is recorded, and what's left is sent", async () => {
  const t = setup();
  await t.tracker.ensure("u1", "r1");
  t.server.fail = new ApiRequestError(0, "network", "offline");
  await t.tracker.onLocations([at(0, 0)]);
  t.server.fail = null;
  await t.tracker.stop();
  expect(t.location.stop).toHaveBeenCalled();
  expect(t.sent).toHaveLength(1);
  await t.tracker.onLocations([at(100, 500)]);
  expect(t.buffer.rows).toHaveLength(0);
});

test("ensure and stop happen in the order they were called", async () => {
  const t = setup();
  const a = t.tracker.ensure("u1", "r1");
  const b = t.tracker.stop();
  const c = t.tracker.ensure("u1", "r2");
  await Promise.all([a, b, c]);
  expect(t.location.started).toBe(true);
  expect(JSON.parse((await t.buffer.getState("active"))!)).toEqual({ userId: "u1", routeId: "r2" });
});
