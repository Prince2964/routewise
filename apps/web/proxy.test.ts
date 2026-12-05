// @vitest-environment node
import { NextRequest } from "next/server";
import { unstable_doesMiddlewareMatch } from "next/experimental/testing/server";
import { describe, expect, it } from "vitest";

import { config, proxy } from "./proxy";

function page(path: string, cookies = "") {
  return new NextRequest(`http://localhost:3000${path}`, { headers: { cookie: cookies } });
}

describe("proxy", () => {
  it("sends signed-out page requests through refresh, keeping the path", () => {
    const res = proxy(page("/orders?status=failed"));
    expect(res.headers.get("location")).toBe(
      "http://localhost:3000/api/auth/refresh?next=%2Forders%3Fstatus%3Dfailed",
    );
  });

  it("lets non-GET requests without a session through (server actions report it themselves)", () => {
    const req = new NextRequest("http://localhost:3000/vehicles", { method: "POST" });
    expect(proxy(req).headers.get("location")).toBeNull();
  });

  it("lets signed-in requests through and passes the path to server components", () => {
    const res = proxy(page("/vehicles", "rw_access=a; rw_csrf=c"));
    expect(res.headers.get("location")).toBeNull();
    expect(res.headers.get("x-middleware-request-x-rw-pathname")).toBe("/vehicles");
  });

  it("leaves customers' tracking pages alone: no redirect, no cookies (#18)", () => {
    for (const cookies of ["", "rw_access=a"]) {
      const res = proxy(page("/t/AbCdEfGhIjKlMnOpQrSt_-", cookies));
      expect(res.headers.get("location")).toBeNull();
      expect(res.cookies.getAll()).toEqual([]);
    }
  });

  it("shows /login to signed-out users", () => {
    const res = proxy(page("/login"));
    expect(res.headers.get("location")).toBeNull();
  });

  it("sends signed-in users from /login to Live Ops, unless /login is showing an error", () => {
    expect(proxy(page("/login", "rw_access=a")).headers.get("location")).toBe(
      "http://localhost:3000/live-ops",
    );
    expect(proxy(page("/login?error=driver_account", "rw_access=a")).headers.get("location")).toBeNull();
  });

  it("issues a CSRF cookie when missing, and keeps an existing one", () => {
    const fresh = proxy(page("/login")).cookies.get("rw_csrf");
    expect(fresh).toMatchObject({ httpOnly: false, sameSite: "lax", path: "/" });
    expect(fresh?.value).toMatch(/^[0-9a-f]{48}$/);
    expect(proxy(page("/login", "rw_csrf=x")).cookies.get("rw_csrf")).toBeUndefined();
  });

  it.each([
    ["/live-ops", true],
    ["/orders", true],
    ["/login", true],
    ["/", true],
    ["/api/auth/login", false],
    ["/api/auth/refresh", false],
    ["/_next/static/chunk.js", false],
    ["/icon.svg", false],
    ["/logo.png", false],
  ])("matcher: %s -> %s", (url, matches) => {
    expect(unstable_doesMiddlewareMatch({ config, url })).toBe(matches);
  });
});
