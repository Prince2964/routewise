// @vitest-environment node
import { describe, expect, it } from "vitest";

import { loginErrorMessage } from "@/lib/login-errors";
import { DRIVER_MESSAGE } from "@/lib/roles";

import { csrfProblem, newCsrfToken, safeNext } from "./security";

describe("safeNext", () => {
  it.each([
    ["/orders", "/orders"],
    ["/orders?status=failed#x", "/orders?status=failed#x"],
    [undefined, "/live-ops"],
    ["", "/live-ops"],
    ["https://evil.example/", "/live-ops"],
    ["//evil.example/", "/live-ops"],
    ["/\\evil.example/", "/live-ops"],
    ["orders", "/live-ops"],
    ["/api/auth/logout", "/live-ops"],
    ["/login", "/live-ops"],
    ["/login?next=/x", "/live-ops"],
  ])("%s -> %s", (input, expected) => {
    expect(safeNext(input)).toBe(expected);
  });
});

describe("csrfProblem", () => {
  const token = "abc123";
  function req(headers: Record<string, string>) {
    return new Request("http://localhost:3000/api/auth/login", { method: "POST", headers });
  }
  const good = { host: "localhost:3000", origin: "http://localhost:3000", "x-csrf-token": token };

  it("accepts a same-origin request with the matching token", () => {
    expect(csrfProblem(req(good), token)).toBeNull();
  });

  it("uses x-forwarded-host behind a proxy", () => {
    const r = req({ ...good, host: "web:3000", origin: "https://app.routewise.in", "x-forwarded-host": "app.routewise.in" });
    expect(csrfProblem(r, token)).toBeNull();
  });

  it("rejects a missing or foreign Origin", () => {
    const { origin: _omit, ...noOrigin } = good;
    expect(csrfProblem(req(noOrigin), token)).not.toBeNull();
    expect(csrfProblem(req({ ...good, origin: "https://evil.example" }), token)).not.toBeNull();
    expect(csrfProblem(req({ ...good, origin: "not a url" }), token)).not.toBeNull();
  });

  it("rejects a missing or wrong token", () => {
    expect(csrfProblem(req(good), undefined)).not.toBeNull();
    expect(csrfProblem(req({ ...good, "x-csrf-token": "other" }), token)).not.toBeNull();
    const { "x-csrf-token": _omit, ...noHeader } = good;
    expect(csrfProblem(req(noHeader), token)).not.toBeNull();
  });

  it("new tokens are random hex", () => {
    const a = newCsrfToken();
    expect(a).toMatch(/^[0-9a-f]{48}$/);
    expect(newCsrfToken()).not.toBe(a);
  });
});

describe("loginErrorMessage", () => {
  it("maps API error codes to user messages", () => {
    expect(loginErrorMessage("invalid_credentials", null)).toBe("Wrong email or password.");
    expect(loginErrorMessage("driver_account", null)).toBe(DRIVER_MESSAGE);
    expect(loginErrorMessage("account_disabled", null)).toMatch(/disabled/);
    expect(loginErrorMessage("csrf_failed", null)).toMatch(/Refresh the page/);
    expect(loginErrorMessage("whatever", null)).toMatch(/Couldn't sign in/);
    expect(loginErrorMessage(undefined, null)).toMatch(/Couldn't sign in/);
  });

  it("rounds Retry-After up to whole minutes", () => {
    expect(loginErrorMessage("too_many_requests", "61")).toBe("Too many attempts. Try again in 2 min.");
    expect(loginErrorMessage("too_many_requests", "5")).toBe("Too many attempts. Try again in 1 min.");
    expect(loginErrorMessage("too_many_requests", null)).toBe("Too many attempts. Try again in 1 min.");
    expect(loginErrorMessage("too_many_requests", "junk")).toBe("Too many attempts. Try again in 1 min.");
  });
});
