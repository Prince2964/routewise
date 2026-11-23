// @vitest-environment node
import { NextRequest } from "next/server";
import { afterEach, describe, expect, it, vi } from "vitest";

import { GET } from "./pod-photo/[stopId]/route";

const ORIGIN = "http://localhost:3000";
const STOP = "0b9c3f8e-2f7a-4f43-9d1e-5d5a2b6c7e10";

function get(stopId: string, cookie = "rw_access=tok-1") {
  return GET(new NextRequest(`${ORIGIN}/api/pod-photo/${stopId}`, { headers: cookie ? { cookie } : {} }), {
    params: Promise.resolve({ stopId }),
  });
}

function apiAnswers(status: number, body: unknown) {
  const fetchMock = vi.fn(
    async () => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } }),
  );
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

afterEach(() => vi.unstubAllGlobals());

describe("GET /api/pod-photo/{stopId}", () => {
  it("asks the API for a short-lived link with the session's token and sends the browser there", async () => {
    const url = "http://localhost:8333/routewise-pod/pod/o/s/a.jpg?X-Amz-Signature=x";
    const fetchMock = apiAnswers(200, { url, expiresAt: "2026-11-23T12:05:00Z" });
    const res = await get(STOP);
    expect(res.status).toBe(302);
    expect(res.headers.get("location")).toBe(url);
    expect(res.headers.get("cache-control")).toBe("no-store");
    const [called, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(called).toBe(`http://localhost:8000/v1/stops/${STOP}/photo`);
    expect((init.headers as Record<string, string>).authorization).toBe("Bearer tok-1");
  });

  it("no photo: 404; not a stop ID: 404 without asking the API", async () => {
    apiAnswers(404, { error: { code: "not_found", message: "x", requestId: null } });
    expect((await get(STOP)).status).toBe(404);
    const fetchMock = apiAnswers(200, {});
    expect((await get("../../v1/me")).status).toBe(404);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("signed out or expired: through the session refresh, back to the planner", async () => {
    const res = await get(STOP, "");
    expect(res.status).toBe(307);
    expect(res.headers.get("location")).toBe(`${ORIGIN}/api/auth/refresh?next=%2Froute-planner`);
    apiAnswers(401, { error: { code: "token_expired", message: "x", requestId: null } });
    expect((await get(STOP)).headers.get("location")).toBe(`${ORIGIN}/api/auth/refresh?next=%2Froute-planner`);
  });
});
