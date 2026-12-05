import type { PlanRoute } from "@routewise/shared";

import { istTime } from "@/lib/alerts";

/**
 * Live Ops' KPI ribbon (#86): today's numbers from the published plan and its progress (the
 * #17 poll, no request of its own), each with a sparkline in 15-minute buckets.
 *
 * On time is the Analytics page's rule (#19): a delivered stop with a window is on time when
 * the driver arrived (or, without "arrived", delivered) by the window's end plus the org's grace.
 * Stops without a window and failed stops don't count either way.
 */

export const BUCKET_MS = 15 * 60_000;
/** Sparklines start at 06:00 IST (or the first event, if earlier). */
export const DAY_START_S = 6 * 3600;

export type Series = (number | null)[];

export type Kpis = {
  stops: number;
  delivered: number;
  failed: number;
  /** null: no delivered stop with a window yet. */
  onTimePct: number | null;
  onTimeEligible: number;
  vansOut: number;
  vans: number;
  cashPaise: number;
  cashDuePaise: number;
  series: { delivered: Series; failed: Series; onTimePct: Series; vansOut: Series; cashPaise: Series };
};

const at = (iso: string | null) => (iso ? Date.parse(iso) : null);

export function computeKpis({
  routes,
  date,
  now,
  graceMinutes,
}: {
  routes: PlanRoute[];
  /** The plan's day, YYYY-MM-DD (IST). */
  date: string;
  now: number;
  graceMinutes: number;
}): Kpis {
  const grace = graceMinutes * 60;
  type Done = { t: number; delivered: boolean; onTime: boolean | null; cash: number };
  const done: Done[] = [];
  let stops = 0;
  let cashDuePaise = 0;
  for (const r of routes) {
    for (const s of r.stops) {
      stops += 1;
      cashDuePaise += s.codAmountPaise ?? 0;
      const t = at(s.completedAt);
      if (t === null || (s.status !== "delivered" && s.status !== "failed")) continue;
      const delivered = s.status === "delivered";
      const reached = at(s.arrivedAt) ?? t;
      const onTime =
        delivered && s.timeWindowEndS != null ? reached <= istTime(date, s.timeWindowEndS + grace) : null;
      done.push({ t, delivered, onTime, cash: delivered ? (s.codCollectedPaise ?? 0) : 0 });
    }
  }
  const spans = routes.flatMap((r) => {
    const start = at(r.startedAt);
    return start === null ? [] : [{ start, end: at(r.completedAt) }];
  });

  const totals = (until: number) => {
    let delivered = 0;
    let failed = 0;
    let eligible = 0;
    let onTime = 0;
    let cash = 0;
    for (const d of done) {
      if (d.t > until) continue;
      if (d.delivered) delivered += 1;
      else failed += 1;
      if (d.onTime !== null) {
        eligible += 1;
        if (d.onTime) onTime += 1;
      }
      cash += d.cash;
    }
    const vansOut = spans.filter((v) => v.start <= until && (v.end === null || v.end > until)).length;
    return { delivered, failed, eligible, onTime, cash, vansOut };
  };

  const series: Kpis["series"] = { delivered: [], failed: [], onTimePct: [], vansOut: [], cashPaise: [] };
  const first = Math.min(istTime(date, DAY_START_S), ...done.map((d) => d.t), ...spans.map((v) => v.start));
  for (let t = first + BUCKET_MS; t < now + BUCKET_MS; t += BUCKET_MS) {
    const x = totals(Math.min(t, now));
    series.delivered.push(x.delivered);
    series.failed.push(x.failed);
    series.onTimePct.push(x.eligible ? (100 * x.onTime) / x.eligible : null);
    series.vansOut.push(x.vansOut);
    series.cashPaise.push(x.cash);
  }

  const x = totals(now);
  return {
    stops,
    delivered: x.delivered,
    failed: x.failed,
    onTimePct: x.eligible ? Math.round((100 * x.onTime) / x.eligible) : null,
    onTimeEligible: x.eligible,
    vansOut: routes.filter((r) => r.status === "in_progress").length,
    vans: routes.filter((r) => r.stops.length > 0).length,
    cashPaise: x.cash,
    cashDuePaise,
    series,
  };
}

/** The sparkline's points in a w×h box (null: a gap). Flat series sit in the middle. */
export function sparkPath(values: Series, w: number, h: number): string {
  const nums = values.filter((v): v is number => v !== null);
  if (nums.length === 0) return "";
  const lo = Math.min(...nums);
  const hi = Math.max(...nums);
  const step = values.length > 1 ? w / (values.length - 1) : 0;
  let d = "";
  let pen = false;
  values.forEach((v, i) => {
    if (v === null) {
      pen = false;
      return;
    }
    const y = hi === lo ? h / 2 : h - ((v - lo) / (hi - lo)) * (h - 2) - 1;
    d += `${pen ? "L" : "M"}${(i * step).toFixed(1)} ${y.toFixed(1)}`;
    pen = true;
  });
  return d;
}
