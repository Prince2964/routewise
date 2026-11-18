// @vitest-environment node
import { readFileSync } from "node:fs";
import path from "node:path";

import { checkRegistration } from "@routewise/shared";
import { describe, expect, it, vi } from "vitest";

import { fieldErrorsOf } from "@/lib/action-result";
import { withDepot } from "@/lib/depot-param";
import { clock, formatPhone, parseClock, plural } from "@/lib/format";
import { listQuery, pageHref } from "@/lib/list-params";

type Case = { input: string; value: string | null; unusual?: boolean };
const { cases } = JSON.parse(
  readFileSync(
    path.resolve(import.meta.dirname, "../../../packages/shared/fixtures/registration-cases.json"),
    "utf8",
  ),
) as { cases: Case[] };

describe("checkRegistration (same cases as the API)", () => {
  it.each(cases.map((c) => [JSON.stringify(c.input), c] as const))("%s", (_, c) => {
    const r = checkRegistration(c.input);
    if (c.value === null) {
      expect(r.ok).toBe(false);
    } else {
      expect(r).toEqual({ ok: true, value: c.value, unusual: c.unusual });
    }
  });
});

describe("format", () => {
  it("formats Indian mobiles and leaves others alone", () => {
    expect(formatPhone("+919811045521")).toBe("+91 98110 45521");
    expect(formatPhone("+447700900123")).toBe("+447700900123");
    expect(formatPhone(null)).toBe("");
  });

  it("converts clock times both ways", () => {
    expect(clock(8 * 3600)).toBe("08:00");
    expect(clock(86400)).toBe("24:00");
    expect(clock(20 * 3600 + 30 * 60)).toBe("20:30");
    expect(parseClock("8:00")).toBe(8 * 3600);
    expect(parseClock("0830")).toBe(8 * 3600 + 30 * 60);
    expect(parseClock("24:00")).toBe(86400);
    for (const bad of ["24:01", "25:00", "08:60", "8", "abc", ""]) expect(parseClock(bad)).toBeNull();
  });

  it("pluralizes", () => {
    expect(plural(1, "vehicle")).toBe("1 vehicle");
    expect(plural(10, "vehicle")).toBe("10 vehicles");
  });
});

describe("list params", () => {
  it("maps page params to API filters", () => {
    expect(listQuery({})).toBe("");
    expect(listQuery({ q: " ravi ", status: "inactive", depot: "d1", type: "Ace" })).toBe(
      "?depot=d1&q=ravi&active=false",
    );
    expect(listQuery({ status: "active", type: "Ace" }, { type: true })).toBe("?active=true&type=Ace");
    expect(listQuery({ q: "x", depot: "d1" }, { depotOnly: true })).toBe("?depot=d1");
  });

  it("builds hrefs with changed params", () => {
    expect(pageHref("/vehicles", { q: "dl", id: "1" }, { id: null, new: "1" })).toBe(
      "/vehicles?q=dl&new=1",
    );
    expect(withDepot("/drivers", "d1")).toBe("/drivers?depot=d1");
    expect(withDepot("/drivers?x=1", null)).toBe("/drivers?x=1");
  });
});

describe("fieldErrorsOf", () => {
  it("maps API error details to form fields", () => {
    expect(
      fieldErrorsOf({
        error: {
          code: "validation_error",
          message: "request is invalid",
          requestId: null,
          details: [
            { loc: ["body", "phone"], message: "not a valid phone number", type: "value_error" },
            { loc: ["body", "phone"], message: "second", type: "x" },
            { loc: ["query", "q"], message: "ignored", type: "x" },
          ],
        },
      }),
    ).toEqual({ phone: "Not a valid phone number" });
    expect(fieldErrorsOf(null)).toEqual({});
  });
});

describe("runAction", () => {
  it("refreshes the session once and retries when an action reports it expired", async () => {
    const { runAction } = await import("@/lib/run-action");
    vi.stubGlobal("document", { cookie: "rw_csrf=t" });
    const fetchMock = vi.fn().mockResolvedValue(new Response(null, { status: 204 }));
    vi.stubGlobal("fetch", fetchMock);
    const expired = { ok: false as const, code: "session_expired", message: "", fieldErrors: {} };
    const action = vi
      .fn()
      .mockResolvedValueOnce(expired)
      .mockResolvedValueOnce({ ok: true, data: 1 });
    const result = await runAction(action, () => {
      throw new Error("should not sign out");
    });
    expect(result).toEqual({ ok: true, data: 1 });
    expect(action).toHaveBeenCalledTimes(2);
    expect(fetchMock).toHaveBeenCalledWith("/api/auth/refresh", expect.objectContaining({ method: "POST" }));
  });

  it("sends the user to sign in when the refresh fails", async () => {
    const { runAction } = await import("@/lib/run-action");
    vi.stubGlobal("document", { cookie: "" });
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(null, { status: 401 })));
    const expired = { ok: false as const, code: "session_expired", message: "", fieldErrors: {} };
    const action = vi.fn().mockResolvedValue(expired);
    const signedOut = vi.fn();
    expect(await runAction(action, signedOut)).toEqual(expired);
    expect(action).toHaveBeenCalledTimes(1);
    expect(signedOut).toHaveBeenCalled();
  });

  it("passes other results straight through", async () => {
    const { runAction } = await import("@/lib/run-action");
    const conflict = { ok: false as const, code: "conflict", message: "x", fieldErrors: {} };
    const action = vi.fn().mockResolvedValue(conflict);
    expect(await runAction(action)).toBe(conflict);
    expect(action).toHaveBeenCalledTimes(1);
  });
});
