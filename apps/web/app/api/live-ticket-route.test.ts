// @vitest-environment node
import { NextRequest } from "next/server";
import { afterEach, describe, expect, it, vi } from "vitest";

import { POST } from "./live/ticket/route";

const ORIGIN = "http://localhost:3000";
const CSRF = "csrf-token-1";

function post(opts: { cookie?: string; origin?: string; csrf?: string } = {}) {
  return POST(
    new NextRequest(`${ORIGIN}/api/live/ticket`, {
      method: "POST",
      headers: {
        host: "localhost:3000",
        origin: opts.origin ?? ORIGIN,
        "x-csrf-token": opts.csrf ?? CSRF,
        cookie: opts.cookie ?? `rw_csrf=${CSRF}; rw_access=tok-1`,
      },
    }),
  );
}

function apiAnswers(status: number, body: unknown) {
  const fetchMock = vi.fn(
    async () => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } }),
  );
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

describe("POST /api/live/ticket", () => {
  it("gets a ticket with the session's token and says where to connect", async () => {
    const fetchMock = apiAnswers(201, { ticket: "t-1", expiresAt: "2026-11-25T12:00:30Z" });
    const res = await post();
    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({
      ticket: "t-1",
      expiresAt: "2026-11-25T12:00:30Z",
      url: "ws://localhost:8000/v1/live",
    });
    expect(res.headers.get("cache-control")).toBe("no-store");
    const [called, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(called).toBe("http://localhost:8000/v1/live/tickets");
    expect(init.method).toBe("POST");
    expect((init.headers as Record<string, string>).authorization).toBe("Bearer tok-1");
  });

  it("the public API URL decides the WebSocket's (https becomes wss)", async () => {
    vi.stubEnv("API_PUBLIC_URL", "https://api.routewise.example/");
    apiAnswers(201, { ticket: "t-1", expiresAt: "2026-11-25T12:00:30Z" });
    expect((await (await post()).json()).url).toBe("wss://api.routewise.example/v1/live");
  });

  it("refuses another site, a missing CSRF token, or no session, without asking the API", async () => {
    const fetchMock = apiAnswers(201, {});
    expect((await post({ origin: "https://evil.example" })).status).toBe(403);
    expect((await post({ csrf: "wrong" })).status).toBe(403);
    expect((await post({ cookie: `rw_csrf=${CSRF}` })).status).toBe(401);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("passes the API's refusals on; an API that's down is a 503", async () => {
    apiAnswers(403, { error: { code: "forbidden", message: "x", requestId: null } });
    const res = await post();
    expect(res.status).toBe(403);
    expect((await res.json()).error.code).toBe("forbidden");
    apiAnswers(500, {});
    expect((await post()).status).toBe(503);
  });
});
