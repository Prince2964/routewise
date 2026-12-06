// @vitest-environment node
import { NextRequest } from "next/server";
import { afterEach, describe, expect, it, vi } from "vitest";

import { GET } from "./track/[token]/route";

const TOKEN = "AbCdEfGhIjKlMnOpQrSt_-";
const ctx = (token: string) => ({ params: Promise.resolve({ token }) });

afterEach(() => vi.unstubAllGlobals());

describe("GET /api/track/{token}", () => {
  it("passes the request on without a session, with the customer's IP, uncached", async () => {
    const fetchMock = vi.fn(async () => Response.json({ status: "next" }));
    vi.stubGlobal("fetch", fetchMock);
    const req = new NextRequest(`http://localhost:3000/api/track/${TOKEN}`, {
      headers: { "x-forwarded-for": "198.51.100.66, 203.0.113.9" },
    });
    const res = await GET(req, ctx(TOKEN));
    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({ status: "next" });
    expect(res.headers.get("cache-control")).toBe("no-store");
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe(`http://localhost:8000/v1/track/${TOKEN}`);
    const headers = init.headers as Record<string, string>;
    expect(headers["x-forwarded-for"]).toBe("203.0.113.9"); // what our proxy added, not the client's claim (#118)
    expect(headers.authorization).toBeUndefined();
  });

  it("refuses malformed tokens without asking the API, and passes 410 and 429 on", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    expect((await GET(new NextRequest("http://localhost:3000/api/track/x"), ctx("../v1/me"))).status).toBe(404);
    expect(fetchMock).not.toHaveBeenCalled();
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => Response.json({ error: { code: "link_expired" } }, { status: 410 })),
    );
    expect((await GET(new NextRequest("http://localhost:3000/api/track/x"), ctx(TOKEN))).status).toBe(410);
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response("{}", { status: 429, headers: { "retry-after": "30" } })),
    );
    const limited = await GET(new NextRequest("http://localhost:3000/api/track/x"), ctx(TOKEN));
    expect([limited.status, limited.headers.get("retry-after")]).toEqual([429, "30"]);
  });
});
