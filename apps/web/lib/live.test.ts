import type { LivePosition } from "@routewise/shared";
import { describe, expect, it } from "vitest";

import { applyMessage, glide, isStale, lastSeen, parseMessage, reconnectDelayMs, STALE_AFTER_MS } from "./live";

function pos(driverId: string, time: string, lat = 28.5): LivePosition {
  return {
    driverId,
    routeId: "r-1",
    vehicleId: "v-1",
    time,
    location: { lat, lng: 77.2 },
    accuracyM: 10,
    speedMps: 0,
    headingDeg: 0,
    batteryPct: 80,
  };
}

describe("applyMessage", () => {
  it("a snapshot fills in every driver; a position replaces its driver's", () => {
    let p = applyMessage({}, { type: "snapshot", positions: [pos("a", "2026-12-05T10:00:00Z"), pos("b", "2026-12-05T10:00:05Z")] });
    expect(Object.keys(p).sort()).toEqual(["a", "b"]);
    p = applyMessage(p, { type: "position", position: pos("a", "2026-12-05T10:00:10Z", 28.6) });
    expect(p.a.location.lat).toBe(28.6);
    expect(p.b.time).toBe("2026-12-05T10:00:05Z");
  });

  it("the newest wins: an older position (a snapshot overlapping live ones) changes nothing", () => {
    const now = applyMessage({}, { type: "position", position: pos("a", "2026-12-05T10:00:10Z", 28.6) });
    const after = applyMessage(now, { type: "snapshot", positions: [pos("a", "2026-12-05T10:00:00Z")] });
    expect(after).toBe(now); // same object: nothing re-renders
    expect(applyMessage(now, { type: "position", position: pos("a", "2026-12-05T10:00:10Z", 1) })).toBe(now);
  });
});

describe("parseMessage", () => {
  it("reads the two kinds of message", () => {
    expect(parseMessage('{"type":"snapshot","positions":[]}')).toEqual({ type: "snapshot", positions: [] });
    const p = pos("a", "2026-12-05T10:00:00Z");
    expect(parseMessage(JSON.stringify({ type: "position", position: p }))).toEqual({ type: "position", position: p });
  });

  it("ignores anything else", () => {
    for (const bad of ["", "nope", "null", '{"type":"other"}', '{"type":"snapshot"}', '{"type":"position"}']) {
      expect(parseMessage(bad)).toBeNull();
    }
    expect(parseMessage(new ArrayBuffer(2))).toBeNull();
  });
});

describe("last seen", () => {
  const t = "2026-12-05T10:00:00Z";
  const at = (s: number) => Date.parse(t) + s * 1000;
  it("says how long ago", () => {
    expect(lastSeen(t, at(-5))).toBe("just now"); // a phone clock slightly ahead
    expect(lastSeen(t, at(59))).toBe("just now");
    expect(lastSeen(t, at(60))).toBe("1 min ago");
    expect(lastSeen(t, at(59 * 60))).toBe("59 min ago");
    expect(lastSeen(t, at(2 * 3600))).toBe("2 h ago");
    expect(lastSeen(t, at(26 * 3600))).toBe("1 d ago");
  });

  it("stale after 5 minutes without a ping", () => {
    expect(isStale(t, Date.parse(t) + STALE_AFTER_MS)).toBe(false);
    expect(isStale(t, Date.parse(t) + STALE_AFTER_MS + 1)).toBe(true);
  });
});

describe("glide", () => {
  const a = { lat: 28.5, lng: 77.2 };
  const b = { lat: 28.6, lng: 77.3 };
  it("starts at the old position, ends at the new one, and goes one way", () => {
    expect(glide(a, b, 0)).toEqual(a);
    expect(glide(a, b, 1)).toEqual(b);
    expect(glide(a, b, 2)).toEqual(b);
    const mid = glide(a, b, 0.5);
    expect(mid.lat).toBeGreaterThan(a.lat);
    expect(mid.lat).toBeLessThan(b.lat);
    expect(glide(a, b, 0.75).lat).toBeGreaterThan(mid.lat);
  });
});

it("reconnects after 1, 2, 4 ... at most 30 s", () => {
  expect([0, 1, 2, 3, 4, 5, 6, 10].map(reconnectDelayMs)).toEqual([1000, 2000, 4000, 8000, 16000, 30000, 30000, 30000]);
});
