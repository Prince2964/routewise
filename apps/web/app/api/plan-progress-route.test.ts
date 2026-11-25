// @vitest-environment node
import { NextRequest } from "next/server";
import { afterEach, describe, expect, it, vi } from "vitest";

import { GET } from "./plans/[planId]/progress/route";

const ORIGIN = "http://localhost:3000";
const PLAN = "0b9c3f8e-2f7a-4f43-9d1e-5d5a2b6c7e10";

function get(planId: string, headers: Record<string, string> = { cookie: "rw_access=tok-1" }) {
  return GET(new NextRequest(`${ORIGIN}/api/plans/${planId}/progress`, { headers }), {
    params: Promise.resolve({ planId }),
  });
}

function apiAnswers(res: () => Response) {
  const fetchMock = vi.fn(async () => res());
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

afterEach(() => vi.unstubAllGlobals());

describe("GET /api/plans/{planId}/progress", () => {
  it("asks the API with the session's token and passes the body and ETag back", async () => {
    const body = JSON.stringify({ planId: PLAN, version: 3, routes: [] });
    const fetchMock = apiAnswers(
      () => new Response(body, { status: 200, headers: { "content-type": "application/json", etag: '"abc"' } }),
    );
    const res = await get(PLAN);
    expect(res.status).toBe(200);
    expect(await res.text()).toBe(body);
    expect(res.headers.get("etag")).toBe('"abc"');
    expect(res.headers.get("cache-control")).toBe("private, no-cache");
    const [called, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(called).toBe(`http://localhost:8000/v1/plans/${PLAN}/progress`);
    const sent = init.headers as Record<string, string>;
    expect(sent.authorization).toBe("Bearer tok-1");
    expect(sent["if-none-match"]).toBeUndefined();
  });

  it("passes If-None-Match on, and an unchanged plan back as an empty 304", async () => {
    const fetchMock = apiAnswers(() => new Response(null, { status: 304, headers: { etag: '"abc"' } }));
    const res = await get(PLAN, { cookie: "rw_access=tok-1", "if-none-match": '"abc"' });
    expect(res.status).toBe(304);
    expect(await res.text()).toBe("");
    expect(res.headers.get("etag")).toBe('"abc"');
    const [, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect((init.headers as Record<string, string>)["if-none-match"]).toBe('"abc"');
  });

  it("no session: 401; not a plan ID: 404; neither asks the API", async () => {
    const fetchMock = apiAnswers(() => new Response("{}", { status: 200 }));
    expect((await get(PLAN, {})).status).toBe(401);
    expect((await get("../../v1/me")).status).toBe(404);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("API errors pass through; an unreachable API is a 503", async () => {
    apiAnswers(() => new Response(JSON.stringify({ error: { code: "token_expired" } }), { status: 401 }));
    expect((await get(PLAN)).status).toBe(401);
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => {
        throw new TypeError("fetch failed");
      }),
    );
    const res = await get(PLAN);
    expect(res.status).toBe(503);
    expect((await res.json()).error.code).toBe("api_unavailable");
  });
});
