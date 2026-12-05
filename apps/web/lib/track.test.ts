import { describe, expect, it } from "vitest";

import { dateIn, dayLabel, detail, etaClock, isFinal, seenAgo, timeIn, windowLabel } from "./track";

const base = { stopsBefore: 0, etaS: 45_000, timeWindow: { startS: 36_000, endS: 43_200 }, date: "2026-12-05" };

describe("tracking page text", () => {
  it("rounds the ETA to 5 minutes", () => {
    expect(etaClock(45_000)).toBe("12:30");
    expect(etaClock(45_100)).toBe("12:30");
    expect(etaClock(45_200)).toBe("12:35");
    expect(etaClock(86_390)).toBe("23:55");
  });

  it("says when and how many stops come first", () => {
    expect(detail({ ...base, status: "next" }, "2026-12-05")).toBe("Arriving around 12:30");
    expect(detail({ ...base, status: "on_the_way", stopsBefore: 3 }, "2026-12-05")).toBe(
      "Arriving around 12:30 · 3 stops before yours",
    );
    expect(detail({ ...base, status: "on_the_way", stopsBefore: 1 }, "2026-12-05")).toContain("1 stop before yours");
    expect(detail({ ...base, status: "scheduled", date: "2026-12-08" }, "2026-12-05")).toBe(
      "Arriving around 12:30 on Tue, 8 Dec",
    );
    expect(detail({ ...base, status: "next", etaS: null }, "2026-12-05")).toBeNull();
  });

  it("explains failed and not-delivered orders; delivered needs no more", () => {
    expect(detail({ ...base, status: "failed" }, "2026-12-05")).toMatch(/contact you/);
    expect(detail({ ...base, status: "not_delivered" }, "2026-12-05")).toMatch(/planned again/);
    expect(detail({ ...base, status: "delivered" }, "2026-12-05")).toBeNull();
    expect(isFinal("delivered") && isFinal("failed") && isFinal("not_delivered")).toBe(true);
    expect(isFinal("next") || isFinal("on_the_way") || isFinal("scheduled")).toBe(false);
  });

  it("formats windows, days and times in the org's time zone", () => {
    expect(windowLabel({ startS: 36_000, endS: 43_200 })).toBe("10:00–12:00");
    expect(windowLabel(null)).toBeNull();
    expect(dayLabel("2026-12-08")).toBe("Tue, 8 Dec");
    expect(timeIn("2026-12-05T08:35:00Z", "Asia/Kolkata")).toBe("14:05");
    expect(dateIn("Asia/Kolkata", new Date("2026-12-05T20:00:00Z"))).toBe("2026-12-06");
    const now = Date.parse("2026-12-05T08:40:00Z");
    expect(seenAgo("2026-12-05T08:39:30Z", now)).toBe("just now");
    expect(seenAgo("2026-12-05T08:37:00Z", now)).toBe("3 min ago");
  });
});
