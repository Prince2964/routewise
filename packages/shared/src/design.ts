// Design tokens shared by apps/web and apps/driver. Source: design/README.md (approved in #28).
// apps/web/app/globals.css mirrors these as CSS variables; a test keeps the two in sync.

/** Route colours for a light map, in order (R1..R10). Routes 11+ reuse them with a dashed line. */
export const ROUTE_COLORS = [
  "#EC4899", // R1
  "#4D7C0F", // R2
  "#075985", // R3
  "#EA580C", // R4
  "#9333EA", // R5
  "#3B82F6", // R6
  "#86198F", // R7
  "#115E59", // R8
  "#3730A3", // R9
  "#0891B2", // R10
] as const;

export type RouteStyle = {
  color: string;
  /** Text colour for labels drawn on `color` (chips, pins): white or near-black, >= 4.5:1. */
  onColor: string;
  dashed: boolean;
  label: string;
};

/** Colour and line style for route number `n` (1-based). */
export function routeStyle(n: number): RouteStyle {
  if (!Number.isInteger(n) || n < 1) throw new RangeError(`route number must be >= 1, got ${n}`);
  const color = ROUTE_COLORS[(n - 1) % ROUTE_COLORS.length];
  return {
    color,
    onColor: contrastRatio("#FFFFFF", color) >= 4.5 ? "#FFFFFF" : "#1C1917",
    dashed: n > ROUTE_COLORS.length,
    label: `R${n}`,
  };
}

/** WCAG 2 relative luminance of a #RRGGBB colour. */
export function relativeLuminance(hex: string): number {
  const m = /^#([0-9a-f]{6})$/i.exec(hex);
  if (!m) throw new RangeError(`expected #RRGGBB, got ${hex}`);
  const [r, g, b] = [0, 2, 4].map((i) => {
    const c = parseInt(m[1].slice(i, i + 2), 16) / 255;
    return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

/** WCAG 2 contrast ratio between two #RRGGBB colours (1..21). */
export function contrastRatio(a: string, b: string): number {
  const [hi, lo] = [relativeLuminance(a), relativeLuminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

export type DeliveryStatus = "on_time" | "delayed" | "failed" | "completed";

/** Status pills: text/icon colour on a tint, always with an icon and a label. */
export const STATUS = {
  on_time: { label: "On time", fg: "#15803D", bg: "#F0FDF4", icon: "clock" },
  delayed: { label: "Delayed", fg: "#B45309", bg: "#FFFBEB", icon: "clock-alert" },
  failed: { label: "Failed", fg: "#B91C1C", bg: "#FEF2F2", icon: "circle-x" },
  completed: { label: "Completed", fg: "#57534E", bg: "#F5F5F4", icon: "circle-check" },
} as const satisfies Record<DeliveryStatus, { label: string; fg: string; bg: string; icon: string }>;

export const BRAND = {
  /** Buttons, links, teal text, active states (white on it: 5.5:1). */
  primary: "#0F766E",
  primaryHover: "#115E59",
  primarySubtle: "#F0FDFA",
  /** Non-text accents only (now line, selection outlines): white on it is 3.7:1. */
  accent: "#0D9488",
} as const;

/**
 * Chart series (#19), for two series side by side (planned vs actual): teal and violet pass the
 * colour-blind and normal-vision separation checks (dataviz validator); the second series is
 * also dashed, so identity never rests on colour alone.
 */
export const CHART = { series1: "#0D9488", series2: "#7C3AED", grid: "#E7E5E4" } as const;

export const TEXT = { primary: "#1C1917", secondary: "#57534E" } as const;

export const MAP = { land: "#F4F1EC", road: "#FFFFFF", water: "#D6E4EA" } as const;
