"use client";

import { useRef, useState } from "react";

import type { Point } from "@/lib/analytics";
import { shortDate } from "@/lib/analytics";
import { cn } from "@/lib/utils";

export type Series = {
  name: string;
  /** A token colour class for the stroke, e.g. "stroke-chart-1". */
  stroke: string;
  /** The same colour as a background class, for the legend and tooltip swatches. */
  swatch: string;
  dashed?: boolean;
  points: Point[];
};

const FORMATS = {
  km: (v: number) => Math.round(v).toLocaleString("en-IN"),
  percent: (v: number) => `${Math.round(v * 10) / 10}%`,
} as const;

const W = 640;
const H = 240;
const PAD = { top: 12, right: 16, bottom: 28, left: 48 };

/** Round axis steps: 1, 2, 2.5 or 5 x 10^n, about four of them. */
export function niceTicks(min: number, max: number, count = 4): number[] {
  if (max <= min) max = min + 1;
  const raw = (max - min) / count;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw) ?? raw;
  const lo = Math.floor(min / step) * step;
  const out: number[] = [];
  for (let v = lo; v <= max + step * 0.999; v += step) out.push(Math.round(v * 1e6) / 1e6);
  return out;
}

/**
 * A daily line chart: one y-axis, 2px lines, null values as gaps, a crosshair and tooltip on
 * hover (or keyboard focus and arrow keys), and a table of the same numbers for screen readers.
 */
export function LineChart({
  label,
  series,
  unit,
  minY,
  maxY,
}: {
  label: string;
  series: Series[];
  /** How values read: whole km, or a percentage. */
  unit: keyof typeof FORMATS;
  /** Start the axis here (e.g. 0) instead of near the smallest value. */
  minY?: number;
  /** End the axis here (e.g. 100 for percentages). */
  maxY?: number;
}) {
  const format = FORMATS[unit];
  const dates = series[0]?.points.map((p) => p.date) ?? [];
  const values = series.flatMap((s) => s.points.map((p) => p.value)).filter((v): v is number => v !== null);
  const [hover, setHover] = useState<number | null>(null);
  const svg = useRef<SVGSVGElement>(null);

  const lo = minY ?? (values.length ? Math.min(...values) : 0);
  const hi = maxY ?? (values.length ? Math.max(...values) : 1);
  const ticks = niceTicks(lo, hi);
  const y0 = ticks[0];
  const y1 = ticks[ticks.length - 1];
  const iw = W - PAD.left - PAD.right;
  const ih = H - PAD.top - PAD.bottom;
  const x = (i: number) => PAD.left + (dates.length <= 1 ? iw / 2 : (i * iw) / (dates.length - 1));
  const y = (v: number) => PAD.top + ih - ((v - y0) / (y1 - y0 || 1)) * ih;

  function path(points: Point[]): string {
    let d = "";
    let pen = false;
    points.forEach((p, i) => {
      if (p.value === null) {
        pen = false;
        return;
      }
      d += `${pen ? "L" : "M"}${x(i).toFixed(1)},${y(p.value).toFixed(1)}`;
      pen = true;
    });
    return d;
  }

  function onMove(e: React.PointerEvent<SVGSVGElement>) {
    const box = svg.current?.getBoundingClientRect();
    if (!box || dates.length === 0) return;
    const px = ((e.clientX - box.left) / box.width) * W;
    const i = Math.round(((px - PAD.left) / iw) * (dates.length - 1));
    setHover(Math.max(0, Math.min(dates.length - 1, i)));
  }

  function onKey(e: React.KeyboardEvent) {
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    e.preventDefault();
    const step = e.key === "ArrowLeft" ? -1 : 1;
    setHover((h) => Math.max(0, Math.min(dates.length - 1, (h ?? (step > 0 ? -1 : dates.length)) + step)));
  }

  // Five date labels at most, always the first and the last.
  const every = Math.max(1, Math.ceil((dates.length - 1) / 4));
  const labelled = dates.map((_, i) => i).filter((i) => i % every === 0 || i === dates.length - 1);
  const isolated = (points: Point[], i: number) =>
    points[i].value !== null && points[i - 1]?.value == null && points[i + 1]?.value == null;

  return (
    <div className="relative">
      <div className="mb-2 flex flex-wrap gap-4 text-xs text-muted-foreground" aria-hidden>
        {series.length > 1
          ? series.map((s) => (
              <span key={s.name} className="inline-flex items-center gap-1.5">
                <svg width="18" height="4" className="overflow-visible">
                  <line
                    x1="0"
                    x2="18"
                    y1="2"
                    y2="2"
                    className={s.stroke}
                    strokeWidth="2"
                    strokeDasharray={s.dashed ? "4 3" : undefined}
                  />
                </svg>
                {s.name}
              </span>
            ))
          : null}
      </div>
      <svg
        ref={svg}
        viewBox={`0 0 ${W} ${H}`}
        className="h-auto w-full touch-none outline-none focus-visible:ring-2 focus-visible:ring-ring"
        role="img"
        aria-label={`${label}. Use the arrow keys to read each day.`}
        tabIndex={0}
        onPointerMove={onMove}
        onPointerLeave={() => setHover(null)}
        onKeyDown={onKey}
        onBlur={() => setHover(null)}
      >
        {ticks.map((t) => (
          <g key={t}>
            <line x1={PAD.left} x2={W - PAD.right} y1={y(t)} y2={y(t)} className="stroke-chart-grid" strokeWidth="1" />
            <text
              x={PAD.left - 8}
              y={y(t)}
              dy="0.32em"
              textAnchor="end"
              className="fill-muted-foreground text-[11px] tabular-nums"
            >
              {format(t)}
            </text>
          </g>
        ))}
        {labelled.map((i) => (
          <text
            key={dates[i]}
            x={x(i)}
            y={H - 8}
            textAnchor={i === 0 ? "start" : i === dates.length - 1 ? "end" : "middle"}
            className="fill-muted-foreground text-[11px]"
          >
            {shortDate(dates[i])}
          </text>
        ))}
        {hover !== null ? (
          <line
            x1={x(hover)}
            x2={x(hover)}
            y1={PAD.top}
            y2={PAD.top + ih}
            className="stroke-muted-foreground"
            strokeWidth="1"
          />
        ) : null}
        {series.map((s) => (
          <g key={s.name}>
            <path
              d={path(s.points)}
              fill="none"
              className={s.stroke}
              strokeWidth="2"
              strokeLinejoin="round"
              strokeLinecap="round"
              strokeDasharray={s.dashed ? "6 4" : undefined}
            />
            {s.points.map((p, i) =>
              p.value !== null && (i === hover || isolated(s.points, i)) ? (
                <circle
                  key={p.date}
                  cx={x(i)}
                  cy={y(p.value)}
                  r="4"
                  className={cn(s.stroke, "fill-card")}
                  strokeWidth="2"
                />
              ) : null,
            )}
          </g>
        ))}
      </svg>
      {hover !== null ? (
        <div
          role="status"
          className="pointer-events-none absolute top-8 z-10 min-w-36 rounded-lg bg-card px-3 py-2 text-xs shadow-panel"
          style={
            x(hover) > W / 2
              ? { right: `${100 - (x(hover) / W) * 100 + 2}%` }
              : { left: `${(x(hover) / W) * 100 + 2}%` }
          }
        >
          <p className="font-semibold">{shortDate(dates[hover], true)}</p>
          {series.map((s) => (
            <p key={s.name} className="mt-1 flex items-center justify-between gap-3">
              <span className="inline-flex items-center gap-1.5 text-muted-foreground">
                <span className={cn("size-2 rounded-full", s.swatch)} aria-hidden />
                {s.name}
              </span>
              <span className="font-medium tabular-nums">
                {s.points[hover].value === null ? "–" : format(s.points[hover].value!)}
              </span>
            </p>
          ))}
        </div>
      ) : null}
      <table className="sr-only">
        <caption>{label}</caption>
        <thead>
          <tr>
            <th scope="col">Date</th>
            {series.map((s) => (
              <th key={s.name} scope="col">
                {s.name}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {dates.map((d, i) => (
            <tr key={d}>
              <th scope="row">{shortDate(d, true)}</th>
              {series.map((s) => (
                <td key={s.name}>{s.points[i].value === null ? "no data" : format(s.points[i].value!)}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** A tiny decorative trend line for a KPI tile (the numbers are in the tile and the charts). */
export function Sparkline({ values }: { values: number[] }) {
  if (values.length < 2) return null;
  const lo = Math.min(...values);
  const hi = Math.max(...values);
  const pts = values
    .map(
      (v, i) =>
        `${((i / (values.length - 1)) * 96 + 2).toFixed(1)},${(22 - ((v - lo) / (hi - lo || 1)) * 18).toFixed(1)}`,
    )
    .join(" ");
  return (
    <svg viewBox="0 0 100 24" className="h-6 w-24 shrink-0" aria-hidden>
      <polyline
        points={pts}
        fill="none"
        className="stroke-chart-1"
        strokeWidth="2"
        strokeLinejoin="round"
        strokeLinecap="round"
        vectorEffect="non-scaling-stroke"
      />
    </svg>
  );
}
