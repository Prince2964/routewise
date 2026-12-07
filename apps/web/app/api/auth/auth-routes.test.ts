// @vitest-environment node
import { NextRequest } from "next/server";
import { describe, expect, it, vi } from "vitest";

import { auth, fakeApi, json } from "@/test/fixtures";

import { POST as demo } from "./demo/route";
import { POST as login } from "./login/route";
import { POST as logout } from "./logout/route";
import { GET as refresh, POST as refreshSilently } from "./refresh/route";

const ORIGIN = "http://localhost:3000";
const CSRF = "csrf-token-1";

function post(path: string, body: unknown, opts: { cookies?: string; headers?: Record<string, string> } = {}) {
  return new NextRequest(`${ORIGIN}${path}`, {
    method: "POST",
    headers: {
      host: "localhost:3000",
      origin: ORIGIN,
      "content-type": "application/json",
      "x-csrf-token": CSRF,
      "x-forwarded-for": "198.51.100.66, 203.0.113.7",
      cookie: opts.cookies ?? `rw_csrf=${CSRF}`,
      ...opts.headers,
    },
    body: JSON.stringify(body),
  });
}

function get(pathAndQuery: string, cookies = "") {
  return new NextRequest(`${ORIGIN}${pathAndQuery}`, {
    headers: { host: "localhost:3000", cookie: cookies },
  });
}

describe("POST /api/auth/login", () => {
  it("sets httpOnly session cookies and returns only the user", async () => {
    const calls = fakeApi({ "/v1/auth/login": () => json(200, auth()) });
    const res = await login(post("/api/auth/login", { email: "a@b.test", password: "pw" }));

    expect(res.status).toBe(200);
    const body = await res.json();
    expect(body).toEqual({ user: auth().user });
    expect(JSON.stringify(body)).not.toContain("access-1");
    expect(JSON.stringify(body)).not.toContain("refresh-1");

    const access = res.cookies.get("rw_access");
    expect(access).toMatchObject({ value: "access-1", httpOnly: true, sameSite: "lax", path: "/", maxAge: 900 });
    const refreshCookie = res.cookies.get("rw_refresh");
    expect(refreshCookie).toMatchObject({
      value: "refresh-1",
      httpOnly: true,
      sameSite: "lax",
      path: "/api/auth",
      maxAge: 30 * 24 * 3600,
    });

    expect(calls).toHaveLength(1);
    expect(calls[0].body).toEqual({ email: "a@b.test", password: "pw" });
    expect(calls[0].headers["x-forwarded-for"]).toBe("203.0.113.7"); // what our proxy added, not the client's claim (#118)
  });

  it("marks cookies Secure in production", async () => {
    vi.stubEnv("NODE_ENV", "production");
    fakeApi({ "/v1/auth/login": () => json(200, auth()) });
    const res = await login(post("/api/auth/login", { email: "a@b.test", password: "pw" }));
    expect(res.cookies.get("rw_access")?.secure).toBe(true);
    expect(res.cookies.get("rw_refresh")?.secure).toBe(true);
  });

  it("rejects a request without the CSRF token", async () => {
    const calls = fakeApi({});
    const res = await login(post("/api/auth/login", { email: "a@b.test", password: "pw" }, { cookies: "" }));
    expect(res.status).toBe(403);
    expect((await res.json()).error.code).toBe("csrf_failed");
    expect(calls).toHaveLength(0);
  });

  it("rejects a cross-origin request", async () => {
    fakeApi({});
    const res = await login(
      post("/api/auth/login", { email: "a@b.test", password: "pw" }, { headers: { origin: "https://evil.example" } }),
    );
    expect(res.status).toBe(403);
  });

  it("validates the body", async () => {
    fakeApi({});
    const res = await login(post("/api/auth/login", { email: "a@b.test" }));
    expect(res.status).toBe(422);
    expect((await res.json()).error.code).toBe("validation_error");
  });

  it("refuses drivers and revokes the session the API just issued", async () => {
    const calls = fakeApi({
      "/v1/auth/login": () => json(200, auth("driver")),
      "/v1/auth/logout": () => new Response(null, { status: 204 }),
    });
    const res = await login(post("/api/auth/login", { email: "d@b.test", password: "pw" }));
    expect(res.status).toBe(403);
    expect((await res.json()).error.code).toBe("driver_account");
    expect(res.cookies.get("rw_access")).toBeUndefined();
    expect(calls.map((c) => c.path)).toEqual(["/v1/auth/login", "/v1/auth/logout"]);
    expect(calls[1].body).toEqual({ refreshToken: "refresh-1" });
  });

  it("passes API errors through, with Retry-After", async () => {
    fakeApi({
      "/v1/auth/login": () =>
        json(429, { error: { code: "too_many_requests", message: "Slow down", requestId: "r1" } }, { "retry-after": "120" }),
    });
    const res = await login(post("/api/auth/login", { email: "a@b.test", password: "pw" }));
    expect(res.status).toBe(429);
    expect(res.headers.get("retry-after")).toBe("120");
    expect((await res.json()).error).toMatchObject({ code: "too_many_requests", message: "Slow down" });
  });

  it("passes wrong credentials through as 401", async () => {
    fakeApi({
      "/v1/auth/login": () =>
        json(401, { error: { code: "invalid_credentials", message: "Wrong email or password", requestId: "r" } }),
    });
    const res = await login(post("/api/auth/login", { email: "a@b.test", password: "bad" }));
    expect(res.status).toBe(401);
    expect((await res.json()).error.code).toBe("invalid_credentials");
  });

  it("returns 503 when the API is unreachable", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("fetch failed")));
    const res = await login(post("/api/auth/login", { email: "a@b.test", password: "pw" }));
    expect(res.status).toBe(503);
    expect((await res.json()).error.code).toBe("service_unavailable");
  });
});

describe("POST /api/auth/logout", () => {
  it("revokes the refresh token and clears both cookies", async () => {
    const calls = fakeApi({ "/v1/auth/logout": () => new Response(null, { status: 204 }) });
    const res = await logout(
      post("/api/auth/logout", {}, { cookies: `rw_csrf=${CSRF}; rw_access=a; rw_refresh=refresh-9` }),
    );
    expect(res.status).toBe(204);
    expect(calls[0].body).toEqual({ refreshToken: "refresh-9" });
    expect(res.cookies.get("rw_access")).toMatchObject({ value: "", maxAge: 0, path: "/" });
    expect(res.cookies.get("rw_refresh")).toMatchObject({ value: "", maxAge: 0, path: "/api/auth" });
  });

  it("still clears cookies when the API is down", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("fetch failed")));
    const res = await logout(post("/api/auth/logout", {}, { cookies: `rw_csrf=${CSRF}; rw_refresh=r` }));
    expect(res.status).toBe(204);
    expect(res.cookies.get("rw_refresh")?.maxAge).toBe(0);
  });

  it("requires the CSRF token", async () => {
    const calls = fakeApi({});
    const res = await logout(post("/api/auth/logout", {}, { cookies: "rw_refresh=r" }));
    expect(res.status).toBe(403);
    expect(calls).toHaveLength(0);
  });
});

describe("GET /api/auth/refresh", () => {
  it("rotates the session and returns to `next`", async () => {
    const calls = fakeApi({ "/v1/auth/refresh": () => json(200, auth("dispatcher", 2)) });
    const res = await refresh(get("/api/auth/refresh?next=%2Forders%3Fstatus%3Dfailed", "rw_refresh=refresh-1"));
    expect(res.status).toBe(307);
    expect(res.headers.get("location")).toBe(`/orders?status=failed`);
    expect(calls[0].body).toEqual({ refreshToken: "refresh-1" });
    expect(res.cookies.get("rw_access")?.value).toBe("access-2");
    expect(res.cookies.get("rw_refresh")?.value).toBe("refresh-2");
  });

  it("sends to /login and clears cookies when the refresh token is rejected", async () => {
    fakeApi({
      "/v1/auth/refresh": () =>
        json(401, { error: { code: "invalid_refresh_token", message: "no", requestId: "r" } }),
    });
    const res = await refresh(get("/api/auth/refresh?next=/vehicles", "rw_refresh=old"));
    expect(res.headers.get("location")).toBe(`/login?next=%2Fvehicles`);
    expect(res.cookies.get("rw_refresh")?.maxAge).toBe(0);
  });

  it("sends to /login without calling the API when there is no refresh cookie", async () => {
    const calls = fakeApi({});
    const res = await refresh(get("/api/auth/refresh?next=/drivers"));
    expect(res.headers.get("location")).toBe(`/login?next=%2Fdrivers`);
    expect(calls).toHaveLength(0);
  });

  it("never redirects off-site", async () => {
    fakeApi({ "/v1/auth/refresh": () => json(200, auth()) });
    const res = await refresh(get("/api/auth/refresh?next=//evil.example/x", "rw_refresh=r"));
    expect(res.headers.get("location")).toBe(`/live-ops`);
  });

  it("stays on the public address behind the proxy, never the container's bind address", async () => {
    // In the console image, request.url is http://0.0.0.0:3000/... (HOSTNAME=0.0.0.0) while
    // the browser came through Caddy at https://DOMAIN.
    fakeApi({});
    const res = await refresh(
      new NextRequest("http://0.0.0.0:3000/api/auth/refresh?next=%2F", {
        headers: {
          host: "routewise-app.duckdns.org",
          "x-forwarded-host": "routewise-app.duckdns.org",
          "x-forwarded-proto": "https",
        },
      }),
    );
    const location = res.headers.get("location") ?? "";
    expect(location).not.toContain("0.0.0.0");
    expect(new URL(location, "https://routewise-app.duckdns.org/api/auth/refresh").href).toBe(
      "https://routewise-app.duckdns.org/login?next=%2F",
    );
  });
});

describe("POST /api/auth/refresh (forms, after an action reports an expired session)", () => {
  it("rotates the session and answers 204", async () => {
    const calls = fakeApi({ "/v1/auth/refresh": () => json(200, auth("dispatcher", 3)) });
    const res = await refreshSilently(
      post("/api/auth/refresh", {}, { cookies: `rw_csrf=${CSRF}; rw_refresh=refresh-2` }),
    );
    expect(res.status).toBe(204);
    expect(calls[0].body).toEqual({ refreshToken: "refresh-2" });
    expect(res.cookies.get("rw_access")?.value).toBe("access-3");
    expect(res.cookies.get("rw_refresh")).toMatchObject({ value: "refresh-3", path: "/api/auth" });
  });

  it("answers 401 and clears cookies when the refresh token is rejected or missing", async () => {
    fakeApi({ "/v1/auth/refresh": () => json(401, { error: { code: "x", message: "x", requestId: null } }) });
    for (const cookies of [`rw_csrf=${CSRF}; rw_refresh=old`, `rw_csrf=${CSRF}`]) {
      const res = await refreshSilently(post("/api/auth/refresh", {}, { cookies }));
      expect(res.status).toBe(401);
      expect((await res.json()).error.code).toBe("session_expired");
      expect(res.cookies.get("rw_refresh")?.maxAge).toBe(0);
    }
  });

  it("requires the CSRF token", async () => {
    const calls = fakeApi({});
    const res = await refreshSilently(post("/api/auth/refresh", {}, { cookies: "rw_refresh=r" }));
    expect(res.status).toBe(403);
    expect(calls).toHaveLength(0);
  });
});

describe("POST /api/auth/demo (#119)", () => {
  it("is a 404 where no demo is set up, without asking the API", async () => {
    vi.stubEnv("DEMO_CONSOLE_EMAIL", "");
    vi.stubEnv("DEMO_CONSOLE_PASSWORD", "");
    const calls = fakeApi({});
    const res = await demo(post("/api/auth/demo", {}));
    expect(res.status).toBe(404);
    expect(calls).toHaveLength(0);
  });

  it("signs in as the demo dispatcher with the server's credentials, never the request's", async () => {
    vi.stubEnv("DEMO_CONSOLE_EMAIL", "try@demo.test");
    vi.stubEnv("DEMO_CONSOLE_PASSWORD", "generated-secret-password");
    const calls = fakeApi({ "/v1/auth/login": () => json(200, auth("dispatcher")) });
    const res = await demo(post("/api/auth/demo", { email: "admin@demo.test", password: "guess" }));

    expect(res.status).toBe(200);
    const body = await res.json();
    expect(body).toEqual({ user: auth("dispatcher").user });
    expect(JSON.stringify(body)).not.toContain("generated-secret-password");
    expect(res.cookies.get("rw_access")?.value).toBe("access-1");
    expect(calls[0].body).toEqual({ email: "try@demo.test", password: "generated-secret-password" });
    expect(calls[0].headers["x-forwarded-for"]).toBe("203.0.113.7");
  });

  it("needs the CSRF token and passes API errors on", async () => {
    vi.stubEnv("DEMO_CONSOLE_EMAIL", "try@demo.test");
    vi.stubEnv("DEMO_CONSOLE_PASSWORD", "generated-secret-password");
    const none = fakeApi({});
    expect((await demo(post("/api/auth/demo", {}, { cookies: "" }))).status).toBe(403);
    expect(none).toHaveLength(0);

    fakeApi({
      "/v1/auth/login": () =>
        json(429, { error: { code: "too_many_requests", message: "Slow down", requestId: "r1" } }, { "retry-after": "60" }),
    });
    const res = await demo(post("/api/auth/demo", {}));
    expect(res.status).toBe(429);
    expect(res.headers.get("retry-after")).toBe("60");
  });
});
