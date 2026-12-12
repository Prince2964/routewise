// Analytics (#19): display maths over GET /v1/analytics. Pure, so it's tested alone. The rules
// behind the API's numbers are in api/app/analytics.py.
import type { Analytics, AnalyticsCounts, AnalyticsDay, AnalyticsDriver } from "@routewise/shared";

export const RANGES = [7, 30, 90] as const;
export type RangeDays = (typeof RANGES)[number];
export const DEFAULT_RANGE: RangeDays = 30;

export function parseRange(value: string | undefined): RangeDays {
  const n = Number(value);
  return (RANGES as readonly number[]).includes(n) ? (n as RangeDays) : DEFAULT_RANGE;
}

/** "YYYY-MM-DD" plus `days` (calendar dates, no time zone involved). */
export function addDays(iso: string, days: number): string {
  const d = new Date(`${iso}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + days);
  return d.toISOString().slice(0, 10);
}

/** The last `days` days ending `today` (inclusive). */
export function rangeEnding(today: string, days: number): { start: string; end: string } {
  return { start: addDays(today, -(days - 1)), end: today };
}

/** Today's date in a time zone, "YYYY-MM-DD". */
export function todayIn(timeZone: string, now = new Date()): string {
  return new Intl.DateTimeFormat("en-CA", {
    timeZone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(now);
}

/** "2026-11-10" -> "10 Nov"; with year: "10 Nov 2026". */
export function shortDate(iso: string, withYear = false): string {
  const [y, m, d] = iso.split("-").map(Number);
  const month = new Date(Date.UTC(y, m - 1, d)).toLocaleString("en-IN", {
    month: "short",
    timeZone: "UTC",
  });
  return withYear ? `${d} ${month} ${y}` : `${d} ${month}`;
}

/** "10 Nov – 9 Dec 2026"; "28 Dec 2026 – 3 Jan 2027" across years. */
export function rangeLabel(start: string, end: string): string {
  const sameYear = start.slice(0, 4) === end.slice(0, 4);
  return `${shortDate(start, !sameYear)} – ${shortDate(end, true)}`;
}

/** Meters -> whole km with Indian grouping: 18420400 -> "18,420". */
export function km(meters: number): string {
  return Math.round(meters / 1000).toLocaleString("en-IN");
}

/** part / whole as a percentage with one decimal, or null when there's nothing to divide. */
export function pct(part: number, whole: number): number | null {
  return whole > 0 ? Math.round((1000 * part) / whole) / 10 : null;
}

export function formatPct(p: number | null): string {
  return p === null ? "–" : `${p.toLocaleString("en-IN", { maximumFractionDigits: 1 })}%`;
}

/** Actual vs planned km over the routes that were tracked: +3.7 means 3.7% more than planned. */
export function deviation(
  c: Pick<AnalyticsCounts, "actualDistanceM" | "trackedPlannedDistanceM" | "trackedRoutes">,
): number | null {
  if (c.trackedRoutes === 0 || c.trackedPlannedDistanceM <= 0) return null;
  return Math.round((1000 * (c.actualDistanceM - c.trackedPlannedDistanceM)) / c.trackedPlannedDistanceM) / 10;
}

/** "+3.7%", "−1.2%" (a real minus), "0%". */
export function signedPct(p: number): string {
  const abs = Math.abs(p).toLocaleString("en-IN", { maximumFractionDigits: 1 });
  return p > 0 ? `+${abs}%` : p < 0 ? `−${abs}%` : "0%";
}

export function onTimePct(c: Pick<AnalyticsCounts, "onTime" | "onTimeEligible">): number | null {
  return pct(c.onTime, c.onTimeEligible);
}

/** Failed as a share of the stops that got an outcome (delivered or failed). */
export function failedPct(c: Pick<AnalyticsCounts, "delivered" | "failed">): number | null {
  return pct(c.failed, c.delivered + c.failed);
}

export type Week = {
  label: string;
  start: string;
  end: string;
  savedM: number;
  baselineM: number;
  percent: number | null;
};

/** Km saved per week: 7-day blocks counted back from the range's last day (so the latest week
 * is whole), the oldest block possibly shorter. Days without savings (no plan) add nothing. */
export function weeklySavings(daily: AnalyticsDay[]): Week[] {
  const weeks: Week[] = [];
  for (let end = daily.length; end > 0; end -= 7) {
    const days = daily.slice(Math.max(0, end - 7), end);
    const savedM = days.reduce((s, d) => s + (d.savings?.distanceM ?? 0), 0);
    const baselineM = days.reduce((s, d) => s + (d.savings?.baselineDistanceM ?? 0), 0);
    weeks.unshift({
      label: "",
      start: days[0].date,
      end: days[days.length - 1].date,
      savedM,
      baselineM,
      percent: pct(savedM, baselineM),
    });
  }
  return weeks.map((w) => ({ ...w, label: shortDate(w.start) }));
}

/** One series for a line chart: null where there's no value (a gap, not a zero). */
export type Point = { date: string; value: number | null };

export function plannedSeries(daily: AnalyticsDay[]): Point[] {
  return daily.map((d) => ({
    date: d.date,
    value: d.trackedRoutes > 0 ? d.trackedPlannedDistanceM / 1000 : null,
  }));
}

export function actualSeries(daily: AnalyticsDay[]): Point[] {
  return daily.map((d) => ({
    date: d.date,
    value: d.trackedRoutes > 0 ? d.actualDistanceM / 1000 : null,
  }));
}

export function onTimeSeries(daily: AnalyticsDay[]): Point[] {
  return daily.map((d) => ({ date: d.date, value: onTimePct(d) }));
}

/** Sparkline values for the KPI tiles (days without routes are left out). */
export function sparks(daily: AnalyticsDay[]) {
  const worked = daily.filter((d) => d.routes > 0);
  return {
    planned: worked.map((d) => d.plannedDistanceM),
    onTime: worked.map((d) => onTimePct(d)).filter((v): v is number => v !== null),
    saved: daily
      .filter((d) => d.savings && d.savings.plans > 0)
      .map((d) => pct(d.savings!.distanceM, d.savings!.baselineDistanceM) ?? 0),
    delivered: worked.map((d) => d.delivered),
  };
}

// --------------------------------------------------------------------------- CSV

function csvCell(v: string | number | null): string {
  if (v === null) return "";
  const s = String(v);
  // Quote anything with a separator or quote, and neutralise spreadsheet formulas.
  const safe = /^[=+\-@\t\r]/.test(s) && typeof v === "string" ? `'${s}` : s;
  return /[",\n\r]/.test(safe) ? `"${safe.replace(/"/g, '""')}"` : safe;
}

function csv(rows: (string | number | null)[][]): string {
  return rows.map((r) => r.map(csvCell).join(",")).join("\r\n") + "\r\n";
}

const COUNT_HEADERS = [
  "routes",
  "planned_km",
  "tracked_routes",
  "tracked_planned_km",
  "actual_km",
  "actual_vs_planned_pct",
  "stops",
  "delivered",
  "failed",
  "not_attempted",
  "on_time_eligible",
  "on_time",
  "on_time_pct",
];

function countCells(c: AnalyticsCounts): (string | number | null)[] {
  const tracked = c.trackedRoutes > 0;
  return [
    c.routes,
    c.plannedDistanceM / 1000,
    c.trackedRoutes,
    c.trackedPlannedDistanceM / 1000,
    tracked ? c.actualDistanceM / 1000 : null,
    deviation(c),
    c.stops,
    c.delivered,
    c.failed,
    c.notAttempted,
    c.onTimeEligible,
    c.onTime,
    onTimePct(c),
  ];
}

/** One row per day of the range. */
export function dailyCsv(a: Analytics): string {
  const head = [
    "date", ...COUNT_HEADERS, "baseline_km", "km_saved", "km_saved_pct", "extra_stops_served",
  ];
  const rows = a.daily.map((d) => [
    d.date,
    ...countCells(d),
    d.savings ? d.savings.baselineDistanceM / 1000 : null,
    d.savings ? d.savings.distanceM / 1000 : null,
    d.savings ? pct(d.savings.distanceM, d.savings.baselineDistanceM) : null,
    d.savings ? d.savings.extraStops : null,
  ]);
  return csv([head, ...rows]);
}

/** One row per driver. */
export function driversCsv(a: Analytics): string {
  const rows = a.drivers.map((d: AnalyticsDriver) => [d.driver?.name ?? "No driver", ...countCells(d)]);
  return csv([["driver", ...COUNT_HEADERS], ...rows]);
}

export type AnalyticsQuery = {
  start: string;
  end: string;
  depot?: string | null;
  driver?: string | null;
  vehicle?: string | null;
};

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const DATE = /^\d{4}-\d{2}-\d{2}$/;

/** The API's query string. Anything malformed is dropped rather than passed on. */
export function apiQuery(q: AnalyticsQuery): string {
  const p = new URLSearchParams();
  if (DATE.test(q.start)) p.set("start", q.start);
  if (DATE.test(q.end)) p.set("end", q.end);
  const ids: [string, string | null | undefined][] = [
    ["depotId", q.depot],
    ["driverId", q.driver],
    ["vehicleId", q.vehicle],
  ];
  for (const [k, v] of ids) if (v && UUID.test(v)) p.set(k, v);
  return `?${p.toString()}`;
}

/** Where a percentage axis starts: 10 points below the lowest value, in tens (90% -> 80). */
export function percentFloor(points: Point[]): number {
  const values = points.map((p) => p.value).filter((v): v is number => v !== null);
  if (values.length === 0) return 0;
  return Math.max(0, Math.floor(Math.min(...values) / 10) * 10 - 10);
}
