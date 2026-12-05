// @vitest-environment node
import { readFileSync } from "node:fs";
import path from "node:path";

import {
  BRAND,
  CHART,
  MAP,
  ROUTE_COLORS,
  STATUS,
  TEXT,
  contrastRatio,
  routeStyle,
} from "@routewise/shared";
import { describe, expect, it } from "vitest";

const css = readFileSync(path.resolve(__dirname, "../app/globals.css"), "utf8");

function cssVar(name: string): string {
  const m = new RegExp(`--${name}:\\s*(#[0-9a-fA-F]{6})`).exec(css);
  if (!m) throw new Error(`--${name} not found in globals.css`);
  return m[1].toUpperCase();
}

describe("globals.css mirrors packages/shared design tokens", () => {
  it("brand and text", () => {
    expect(cssVar("brand")).toBe(BRAND.primary);
    expect(cssVar("primary")).toBe(BRAND.primary);
    expect(cssVar("ring")).toBe(BRAND.primary);
    expect(cssVar("brand-hover")).toBe(BRAND.primaryHover);
    expect(cssVar("brand-subtle")).toBe(BRAND.primarySubtle);
    expect(cssVar("brand-accent")).toBe(BRAND.accent);
    expect(cssVar("foreground")).toBe(TEXT.primary);
    expect(cssVar("muted-foreground")).toBe(TEXT.secondary);
  });

  it("statuses", () => {
    for (const [key, s] of Object.entries(STATUS)) {
      const name = key.replace("_", "-");
      expect(cssVar(`status-${name}-fg`), key).toBe(s.fg);
      expect(cssVar(`status-${name}-bg`), key).toBe(s.bg);
    }
  });

  it("routes and map", () => {
    ROUTE_COLORS.forEach((c, i) => expect(cssVar(`route-${i + 1}`)).toBe(c));
    expect(cssVar("map-land")).toBe(MAP.land);
    expect(cssVar("map-road")).toBe(MAP.road);
    expect(cssVar("map-water")).toBe(MAP.water);
  });

  it("charts", () => {
    expect(cssVar("chart-1")).toBe(CHART.series1);
    expect(cssVar("chart-2")).toBe(CHART.series2);
    expect(cssVar("chart-grid")).toBe(CHART.grid);
  });
});

describe("contrast (WCAG AA)", () => {
  it("matches known reference values", () => {
    expect(contrastRatio("#000000", "#FFFFFF")).toBeCloseTo(21, 5);
    expect(contrastRatio("#777777", "#FFFFFF")).toBeCloseTo(4.48, 2);
  });

  it("text colours pass 4.5:1 on white and on the page background", () => {
    const page = cssVar("background");
    for (const fg of [TEXT.primary, TEXT.secondary, BRAND.primary, BRAND.primaryHover]) {
      expect(contrastRatio(fg, "#FFFFFF"), fg).toBeGreaterThanOrEqual(4.5);
      expect(contrastRatio(fg, page), fg).toBeGreaterThanOrEqual(4.5);
    }
    expect(contrastRatio("#FFFFFF", BRAND.primary)).toBeGreaterThanOrEqual(4.5);
  });

  it("status text passes 4.5:1 on its tint", () => {
    for (const s of Object.values(STATUS)) {
      expect(contrastRatio(s.fg, s.bg), s.label).toBeGreaterThanOrEqual(4.5);
    }
  });

  it("route lines stand out from the map land (3:1, non-text)", () => {
    for (const c of ROUTE_COLORS) {
      expect(contrastRatio(c, MAP.land), c).toBeGreaterThanOrEqual(3);
    }
  });

  it("route chip labels pass 4.5:1 on every route colour", () => {
    for (let n = 1; n <= ROUTE_COLORS.length; n++) {
      const { color, onColor } = routeStyle(n);
      expect(contrastRatio(onColor, color), `R${n}`).toBeGreaterThanOrEqual(4.5);
    }
  });
});

describe("routeStyle", () => {
  it("numbers routes from 1 with solid lines up to 10", () => {
    expect(routeStyle(1)).toMatchObject({ color: ROUTE_COLORS[0], dashed: false, label: "R1" });
    expect(routeStyle(10)).toMatchObject({ color: ROUTE_COLORS[9], dashed: false, label: "R10" });
  });

  it("reuses colours with dashed lines from route 11", () => {
    expect(routeStyle(11)).toMatchObject({ color: ROUTE_COLORS[0], dashed: true, label: "R11" });
    expect(routeStyle(23)).toMatchObject({ color: ROUTE_COLORS[2], dashed: true, label: "R23" });
  });

  it("rejects non-positive and fractional numbers", () => {
    expect(() => routeStyle(0)).toThrow(RangeError);
    expect(() => routeStyle(1.5)).toThrow(RangeError);
  });
});
