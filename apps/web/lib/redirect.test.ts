// @vitest-environment node
import { describe, expect, it } from "vitest";

import { redirectTo } from "./redirect";

describe("redirectTo", () => {
  it("sends a relative Location", () => {
    const res = redirectTo("/login?next=%2F");
    expect(res.status).toBe(307);
    expect(res.headers.get("location")).toBe("/login?next=%2F");
  });

  it("refuses anything that isn't a path on this site", () => {
    for (const bad of ["https://evil.example/", "//evil.example/", "/\\evil.example", "login"]) {
      expect(() => redirectTo(bad)).toThrow();
    }
  });
});
