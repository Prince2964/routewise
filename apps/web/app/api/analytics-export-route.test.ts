// @vitest-environment node
import { NextRequest } from "next/server";
import { afterEach, describe, expect, it, vi } from "vitest";

import { GET } from "./analytics/export/route";

const ORIGIN = "http://localhost:3000";
const ZERO = {
  routes: 1,
  plannedDistanceM: 12_000,
  trackedRoutes: 0,
  trackedPlannedDistanceM: 0,
  actualDistanceM: 0,
  stops: 2,
  delivered: 2,
  failed: 0,
  notAttempted: 0,
  onTimeEligible: 0,
  onTime: 0,
};
const BODY = {
  start: "2026-11-01",
  end: "2026-11-01",
  timezone: "Asia/Kolkata",
  totals: ZERO,
  savings: null,
  failureReasons: [],
  daily: [{ ...ZERO, date: "2026-11-01", savings: null }],
  drivers: [{ ...ZERO, driver: { id: "d1", name: "Ravi" } }],
};

function req(query: string, cookie = "rw_access=tok-1") {
  return new NextRequest(`${ORIGIN}/api/analytics/export${query}`, {
    headers: { cookie },
  });
}

afterEach(() => vi.unstubAllGlobals());

describe("GET /api/analytics/export", () => {
  it("asks the API with the session token and returns a CSV download", async () => {
    const fetchMock = vi.fn(async () => Response.json(BODY));
    vi.stubGlobal("fetch", fetchMock);
    const res = await GET(req("?start=2026-11-01&end=2026-11-01&driver=nope"));
    expect(res.status).toBe(200);
    expect(res.headers.get("content-type")).toBe("text/csv; charset=utf-8");
    expect(res.headers.get("content-disposition")).toBe(
      'attachment; filename="routewise-daily-2026-11-01-to-2026-11-01.csv"',
    );
    const text = await res.text();
    expect(text.split("\r\n")[1].startsWith("2026-11-01,1,12,0,0,,")).toBe(true);
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://localhost:8000/v1/analytics?start=2026-11-01&end=2026-11-01"); // a bad id is dropped
    expect((init.headers as Record<string, string>).authorization).toBe("Bearer tok-1");
  });

  it("exports one row per driver with by=driver", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => Response.json(BODY)),
    );
    const res = await GET(req("?start=2026-11-01&end=2026-11-01&by=driver"));
    expect(res.headers.get("content-disposition")).toContain("routewise-drivers-");
    expect((await res.text()).split("\r\n")[1].startsWith("Ravi,1,12,")).toBe(true);
  });

  it("sends an expired session through refresh, and passes API errors on", async () => {
    vi.stubGlobal("fetch", vi.fn());
    const none = await GET(req("?start=2026-11-01&end=2026-11-01", ""));
    expect(none.status).toBe(307);
    expect(none.headers.get("location")).toContain("/api/auth/refresh?next=%2Fanalytics");
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response("{}", { status: 422 })),
    );
    expect((await GET(req("?start=x&end=y"))).status).toBe(422);
  });
});
