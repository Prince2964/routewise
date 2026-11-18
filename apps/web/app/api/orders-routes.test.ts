// @vitest-environment node
import { NextRequest } from "next/server";
import { describe, expect, it, vi } from "vitest";

import { POST as upload } from "./imports/route";
import { GET as template } from "./orders/template/route";

const ORIGIN = "http://localhost:3000";
const CSRF = "csrf-1";

function uploadRequest(file: File | null, cookies = `rw_csrf=${CSRF}; rw_access=tok-1`, headers: Record<string, string> = {}) {
  const form = new FormData();
  if (file) form.set("file", file);
  return new NextRequest(`${ORIGIN}/api/imports`, {
    method: "POST",
    headers: { host: "localhost:3000", origin: ORIGIN, "x-csrf-token": CSRF, cookie: cookies, ...headers },
    body: form,
  });
}

describe("POST /api/imports", () => {
  it("forwards the file with the session token and returns the API's answer", async () => {
    const fetchMock = vi.fn(async (_url: string, init: RequestInit) => {
      const body = init.body as FormData;
      const f = body.get("file") as File;
      expect(f.name).toBe("orders.csv");
      expect(await f.text()).toBe("Order,Address\nA1,Saket\n");
      return new Response(JSON.stringify({ id: "job-1", status: "staged" }), {
        status: 201,
        headers: { "content-type": "application/json" },
      });
    });
    vi.stubGlobal("fetch", fetchMock);
    const res = await upload(uploadRequest(new File(["Order,Address\nA1,Saket\n"], "orders.csv")));
    expect(res.status).toBe(201);
    expect(await res.json()).toEqual({ id: "job-1", status: "staged" });
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("http://localhost:8000/v1/imports");
    expect((init.headers as Record<string, string>).authorization).toBe("Bearer tok-1");
  });

  it("needs the CSRF token, a session and a file", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    const file = new File(["x"], "orders.csv");
    expect((await upload(uploadRequest(file, "rw_access=tok-1"))).status).toBe(403);
    const expired = await upload(uploadRequest(file, `rw_csrf=${CSRF}`));
    expect(expired.status).toBe(401);
    expect((await expired.json()).error.code).toBe("session_expired");
    expect((await upload(uploadRequest(null))).status).toBe(422);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("rejects files over 5 MB before sending them on", async () => {
    vi.stubGlobal("fetch", vi.fn());
    const big = new File([new Uint8Array(5 * 1024 * 1024 + 1)], "big.csv");
    const res = await upload(uploadRequest(big));
    expect(res.status).toBe(422);
    expect((await res.json()).error.message).toMatch(/5 MB/);
  });

  it("reports an expired token from the API as session_expired", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("{}", { status: 401 })));
    const res = await upload(uploadRequest(new File(["x"], "orders.csv")));
    expect((await res.json()).error.code).toBe("session_expired");
  });
});

describe("GET /api/orders/template", () => {
  it("streams the API's file as a download", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response("Order ref,Address\n", {
        headers: {
          "content-type": "text/csv",
          "content-disposition": 'attachment; filename="routewise-orders.csv"',
        },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const res = await template(
      new NextRequest(`${ORIGIN}/api/orders/template?format=csv`, { headers: { cookie: "rw_access=tok-1" } }),
    );
    expect(res.status).toBe(200);
    expect(res.headers.get("content-disposition")).toContain("routewise-orders.csv");
    expect(await res.text()).toBe("Order ref,Address\n");
    expect(fetchMock.mock.calls[0][0]).toBe("http://localhost:8000/v1/orders/template?format=csv");
  });

  it("goes through the session refresh when signed out", async () => {
    vi.stubGlobal("fetch", vi.fn());
    const res = await template(new NextRequest(`${ORIGIN}/api/orders/template`));
    expect(res.headers.get("location")).toBe(`${ORIGIN}/api/auth/refresh?next=%2Forders`);
  });
});
