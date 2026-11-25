/**
 * Live tracking on the phone (#17). While the driver's route is in progress, a location
 * foreground service (the "RouteWise is sharing your location" notification) delivers fixes to
 * a background task, even with the screen off. Each fix the policy keeps (policy.ts) is saved in
 * the ping buffer (buffer.ts), and the buffer is sent to `POST /v1/tracking/pings`.
 *
 * - **Sending happens in the location callback**, at most every `SEND_EVERY_MS`: React
 *   Native pauses JS timers in the background, so a timer can't do it. While the app is open,
 *   TrackingProvider also sends on a timer and when the app comes back.
 * - **Failures:** no signal, 5xx or 429 leave the pings for next time (they pile up offline,
 *   capped at a day). Any other refusal drops that batch: it would never be accepted. An
 *   expired login waits for the driver to sign in again.
 * - **What's tracked** is kept in the buffer's state table (`active`), so a fix delivered after
 *   the app was closed still lands in the right driver's buffer. Without a signed-in session in
 *   memory, pings are only saved; they go when the app opens.
 * - Starting the service needs the app on screen (Android's rule for a location foreground
 *   service under "While using the app" permission): `ensure` is called from the app, never the
 *   background.
 */
import type { PingBatchIn, PingIn } from "@routewise/shared";

import { ApiRequestError } from "../api/client";
import type { PingBuffer } from "./buffer";
import { type Fix, gpsIntervalMs, keep } from "./policy";

export const SEND_EVERY_MS = 10_000;
/** A send that hasn't finished in this long is assumed lost (a fetch can hang offline). */
const SEND_STALE_MS = 60_000;
const BATTERY_CACHE_MS = 60_000;
/** Most batches in one go (500 pings each): a day offline is 18 batches. */
const MAX_BATCHES = 20;

export type LocationService = {
  start(opts: { intervalMs: number }): Promise<void>;
  stop(): Promise<void>;
  isStarted(): Promise<boolean>;
};

export type TrackerDeps = {
  buffer: PingBuffer;
  location: LocationService;
  /** 0..1, or null when unknown. */
  battery(): Promise<number | null>;
  /** Ask for what the notification needs (Android 13+: permission to show notifications). */
  allowNotifications(): Promise<void>;
  uuid(): string;
  now(): number;
};

/** A fix as expo-location delivers it (LocationObject). */
export type RawLocation = {
  timestamp: number;
  coords: {
    latitude: number;
    longitude: number;
    accuracy: number | null;
    speed: number | null;
    heading: number | null;
  };
};

type Active = { userId: string; routeId: string };
type Session = { userId: string; post: (path: string, body: unknown) => Promise<unknown> };

function orNull(v: number | null | undefined, ok: (v: number) => boolean): number | null {
  return v === null || v === undefined || Number.isNaN(v) || !ok(v) ? null : v;
}

function toFix(l: RawLocation): Fix {
  return {
    time: l.timestamp,
    lat: l.coords.latitude,
    lng: l.coords.longitude,
    accuracyM: orNull(l.coords.accuracy, (v) => v >= 0),
    speedMps: orNull(l.coords.speed, (v) => v >= 0), // Android reports -1 when it doesn't know
    headingDeg: orNull(l.coords.heading, (v) => v >= 0 && v < 360),
  };
}

function toPing(f: Fix, battery: number | null): PingIn {
  return {
    time: new Date(f.time).toISOString(),
    lat: f.lat,
    lng: f.lng,
    accuracyM: f.accuracyM,
    speedMps: f.speedMps,
    headingDeg: f.headingDeg,
    batteryPct: battery === null ? null : Math.round(battery * 100),
  };
}

/** Keep the pings for later (true) or drop the batch (false)? Also: stop for now? */
function onFailure(e: unknown): "retry" | "drop" | "signed_out" {
  if (!(e instanceof ApiRequestError)) return "retry";
  if (e.code === "session_expired") return "signed_out";
  if (e.status === 0 || e.status >= 500 || e.status === 429 || e.status === 401) return "retry";
  return "drop";
}

export class Tracker {
  private session: Session | null = null;
  private lastKept: Fix | null = null;
  private intervalMs: number | null = null;
  private lastSendAt = 0;
  private sending: { at: number; done: Promise<void> } | null = null;
  private batteryCache: { at: number; level: number | null } | null = null;
  /** ensure and stop run one after another, in the order they were called. */
  private queue: Promise<unknown> = Promise.resolve();

  constructor(private readonly deps: TrackerDeps) {}

  private serial<T>(fn: () => Promise<T>): Promise<T> {
    const run = this.queue.then(fn, fn);
    this.queue = run.catch(() => undefined);
    return run;
  }

  /** The signed-in driver and how to reach the API (null at sign-out). */
  setSession(session: Session | null): void {
    this.session = session;
  }

  private async active(): Promise<Active | null> {
    const raw = await this.deps.buffer.getState("active");
    return raw ? (JSON.parse(raw) as Active) : null;
  }

  private async battery(): Promise<number | null> {
    const now = this.deps.now();
    if (this.batteryCache && now - this.batteryCache.at < BATTERY_CACHE_MS) return this.batteryCache.level;
    let level: number | null = null;
    try {
      level = await this.deps.battery();
    } catch {
      level = null;
    }
    this.batteryCache = { at: now, level };
    return level;
  }

  /**
   * Track this route (call with the app on screen). Starts the service, or updates how often it
   * asks for a fix when the battery tier changed. Throws when it can't start (no location
   * permission, location turned off): the app tells the driver.
   */
  ensure(userId: string, routeId: string): Promise<void> {
    return this.serial(() => this.doEnsure(userId, routeId));
  }

  private async doEnsure(userId: string, routeId: string): Promise<void> {
    const active = await this.active();
    if (!active || active.userId !== userId || active.routeId !== routeId) {
      await this.deps.buffer.setState("active", JSON.stringify({ userId, routeId }));
      this.lastKept = null;
    }
    this.batteryCache = null; // a fresh reading: the app just came back
    const intervalMs = gpsIntervalMs(await this.battery());
    if (intervalMs === this.intervalMs && (await this.deps.location.isStarted())) return;
    await this.deps.allowNotifications().catch(() => undefined);
    await this.deps.location.start({ intervalMs });
    this.intervalMs = intervalMs;
  }

  /** Stop tracking (route ended, signed out, not today any more) and send what's left. */
  stop(): Promise<void> {
    return this.serial(() => this.doStop());
  }

  private async doStop(): Promise<void> {
    await this.deps.buffer.setState("active", null);
    this.lastKept = null;
    this.intervalMs = null;
    try {
      if (await this.deps.location.isStarted()) await this.deps.location.stop();
    } finally {
      await this.send({ force: true });
    }
  }

  /** The background task's callback: keep what the policy keeps, then maybe send. */
  async onLocations(locations: readonly RawLocation[]): Promise<void> {
    const active = await this.active();
    if (!active) return;
    const battery = await this.battery();
    for (const l of [...locations].sort((a, b) => a.timestamp - b.timestamp)) {
      const fix = toFix(l);
      if (!keep(this.lastKept, fix, battery)) continue;
      await this.deps.buffer.add(active.userId, active.routeId, toPing(fix, battery));
      this.lastKept = fix;
    }
    await this.send();
  }

  /** Send what's buffered, at most every SEND_EVERY_MS unless forced; one send at a time. */
  send({ force = false } = {}): Promise<void> {
    const now = this.deps.now();
    if (this.sending && now - this.sending.at < SEND_STALE_MS) return this.sending.done;
    if (!this.session || (!force && now - this.lastSendAt < SEND_EVERY_MS)) return Promise.resolve();
    this.lastSendAt = now;
    const done = this.sendAll(this.session).finally(() => {
      if (this.sending?.done === done) this.sending = null;
    });
    this.sending = { at: now, done };
    return done;
  }

  private async sendAll(session: Session): Promise<void> {
    const { buffer } = this.deps;
    await buffer.prune(this.deps.now());
    const deviceId = await this.deviceId();
    for (let i = 0; i < MAX_BATCHES; i++) {
      const batch = await buffer.next(session.userId);
      if (!batch.length) return;
      const body: PingBatchIn = { deviceId, routeId: batch[0].routeId, pings: batch.map((b) => b.ping) };
      try {
        await session.post("/v1/tracking/pings", body);
      } catch (e) {
        if (onFailure(e) !== "drop") return; // try again next time
      }
      await buffer.remove(batch.map((b) => b.seq));
    }
  }

  /** This install's ID: random, made once, kept with the buffer. */
  private async deviceId(): Promise<string> {
    const saved = await this.deps.buffer.getState("device_id");
    if (saved) return saved;
    const id = `app-${this.deps.uuid()}`;
    await this.deps.buffer.setState("device_id", id);
    return id;
  }
}
