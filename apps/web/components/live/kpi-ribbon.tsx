import { FloatingPanel } from "@/components/rw/floating-panel";
import { formatRupees } from "@/lib/format";
import { type Kpis, type Series, sparkPath } from "@/lib/kpis";
import { cn } from "@/lib/utils";

const W = 56;
const H = 24;

function Sparkline({ values, label }: { values: Series; label: string }) {
  const d = sparkPath(values, W, H);
  return (
    <svg
      viewBox={`0 0 ${W} ${H}`}
      width={W}
      height={H}
      className="shrink-0 overflow-visible"
      role="img"
      aria-label={label}
      data-testid="sparkline"
    >
      {d ? <path d={d} fill="none" className="stroke-chart-1" strokeWidth={1.75} strokeLinecap="round" strokeLinejoin="round" /> : null}
    </svg>
  );
}

type Tile = { key: string; label: string; value: string; caption: string; series: Series; trend: string };

export function kpiTiles(k: Kpis): Tile[] {
  return [
    {
      key: "delivered",
      label: "Delivered",
      value: String(k.delivered),
      caption: `of ${k.stops} stops`,
      series: k.series.delivered,
      trend: "Stops delivered over the day",
    },
    {
      key: "failed",
      label: "Failed",
      value: String(k.failed),
      caption: k.stops ? `${Math.round((100 * k.failed) / k.stops)}% of stops` : "of 0 stops",
      series: k.series.failed,
      trend: "Failed stops over the day",
    },
    {
      key: "on-time",
      label: "On time",
      value: k.onTimePct === null ? "—" : `${k.onTimePct}%`,
      caption: k.onTimeEligible ? `of ${k.onTimeEligible} with a window` : "no windowed stop yet",
      series: k.series.onTimePct,
      trend: "Share delivered on time over the day",
    },
    {
      key: "vans",
      label: "Vans out",
      value: String(k.vansOut),
      caption: `of ${k.vans} on the road`,
      series: k.series.vansOut,
      trend: "Vans on the road over the day",
    },
    {
      key: "cash",
      label: "Cash collected",
      value: formatRupees(k.cashPaise),
      caption: `of ${formatRupees(k.cashDuePaise)} due`,
      series: k.series.cashPaise,
      trend: "Cash collected over the day",
    },
  ];
}

/** Today's numbers at a glance (#86), each with a sparkline in 15-minute buckets. Every label
 * and caption is whole on one line: tiles are as wide as their text, and the ribbon is as wide
 * as its tiles, scrolling sideways (on a phone) rather than cutting or wrapping them. */
export function KpiRibbon({
  kpis,
  className,
  ref,
}: {
  kpis: Kpis;
  className?: string;
  ref?: React.Ref<HTMLElement>;
}) {
  return (
    <FloatingPanel
      ref={ref}
      aria-label="Today's numbers"
      data-map-avoid="top"
      data-testid="kpi-ribbon"
      className={cn("pointer-events-auto w-fit max-w-full min-w-0 overflow-x-auto", className)}
    >
      <dl className="flex w-max divide-x divide-border">
        {kpiTiles(kpis).map((t) => (
          // The sparkline sits in the <dd> (a <dl> takes only <dt>/<dd> pairs), at the tile's right.
          <div key={t.key} className="relative py-2.5 pr-[72px] pl-3 xl:pl-4" data-testid={`kpi-${t.key}`}>
            <dt className="text-[11px] font-semibold tracking-[0.06em] whitespace-nowrap text-muted-foreground uppercase">
              {t.label}
            </dt>
            <dd className="flex items-baseline gap-1.5 whitespace-nowrap">
              <span className="text-lg leading-6 font-bold tabular-nums">{t.value}</span>
              <span className="text-xs text-muted-foreground" data-testid="kpi-caption">
                {t.caption}
              </span>
              <span className="absolute top-1/2 right-3 -translate-y-1/2">
                <Sparkline values={t.series} label={t.trend} />
              </span>
            </dd>
          </div>
        ))}
      </dl>
    </FloatingPanel>
  );
}
