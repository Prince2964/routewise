import type { Analytics } from "@routewise/shared";
import { BarChart3 } from "lucide-react";

import { LineChart, Sparkline } from "@/components/analytics/line-chart";
import { EmptyState } from "@/components/rw/empty-state";
import {
  actualSeries,
  deviation,
  failedPct,
  formatPct,
  km,
  onTimePct,
  onTimeSeries,
  percentFloor,
  plannedSeries,
  signedPct,
  sparks,
  weeklySavings,
} from "@/lib/analytics";
import { formatRupees, plural } from "@/lib/format";
import { FAILURE_REASON_LABELS } from "@/lib/planner";
import { cn } from "@/lib/utils";

function Card({
  title,
  subtitle,
  action,
  children,
  className,
}: {
  title: string;
  subtitle?: string;
  action?: React.ReactNode;
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <section aria-label={title} className={cn("rounded-xl bg-card p-5 shadow-card sm:p-6", className)}>
      <div className="mb-4 flex flex-wrap items-start justify-between gap-2">
        <div>
          <h2 className="text-base font-semibold">{title}</h2>
          {subtitle ? <p className="mt-0.5 text-sm text-muted-foreground">{subtitle}</p> : null}
        </div>
        {action}
      </div>
      {children}
    </section>
  );
}

function Tile({ label, value, sub, spark }: { label: string; value: string; sub: React.ReactNode; spark: number[] }) {
  return (
    <section aria-label={label} className="rounded-xl bg-card p-5 shadow-card">
      <div className="flex items-start justify-between gap-3">
        <h2 className="text-xs font-semibold tracking-wider text-muted-foreground uppercase">{label}</h2>
        <Sparkline values={spark} />
      </div>
      <p className="mt-3 text-3xl font-bold tabular-nums">{value}</p>
      <p className="mt-1 text-sm text-muted-foreground">{sub}</p>
    </section>
  );
}

export function AnalyticsView({ data, exportBase }: { data: Analytics; exportBase: string }) {
  const t = data.totals;
  if (t.routes === 0) {
    return (
      <div className="mt-6 rounded-xl bg-card shadow-card">
        <EmptyState
          icon={BarChart3}
          title="No published routes in this period"
          description="Km planned vs actual, on-time % and km saved appear here once plans are published and driven."
        />
      </div>
    );
  }
  const dev = deviation(t);
  const onTime = onTimePct(t);
  const failed = failedPct(t);
  const s = sparks(data.daily);
  const weeks = weeklySavings(data.daily);
  const maxWeek = Math.max(1, ...weeks.map((w) => w.savedM));
  const savedPct = data.savings
    ? data.savings.plans > 0 && data.savings.baselineDistanceM > 0
      ? (100 * data.savings.distanceM) / data.savings.baselineDistanceM
      : null
    : null;
  const untracked = t.routes - t.trackedRoutes;

  return (
    <div className="mt-6 space-y-6">
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <Tile
          label="Km planned"
          value={km(t.plannedDistanceM)}
          spark={s.planned}
          sub={
            t.trackedRoutes > 0 ? (
              <>
                actual <span className="font-medium text-foreground">{km(t.actualDistanceM)}</span>{" "}
                <span className={cn(dev !== null && dev > 5 && "text-status-delayed")}>
                  ({dev === null ? "–" : signedPct(dev)})
                </span>
                {untracked > 0 ? ` on ${plural(t.trackedRoutes, "tracked route")}` : null}
              </>
            ) : (
              "no GPS yet"
            )
          }
        />
        <Tile
          label="On time"
          value={formatPct(onTime)}
          spark={s.onTime}
          sub={
            t.onTimeEligible > 0
              ? `${t.onTime.toLocaleString("en-IN")} of ${plural(t.onTimeEligible, "timed delivery", "timed deliveries")}`
              : "no time windows"
          }
        />
        <Tile
          label="Km saved"
          value={data.savings ? (savedPct === null ? "–" : `${Math.round(savedPct)}%`) : "–"}
          spark={s.saved}
          sub={
            data.savings ? (
              <>
                {data.savings.plans > 0 ? (
                  <>
                    <span className="font-medium text-foreground">{km(data.savings.distanceM)} km</span>{" "}
                    vs nearest-neighbour
                    {data.savings.rupeesPaise > 0 ? ` · ${formatRupees(data.savings.rupeesPaise)}` : null}
                  </>
                ) : data.savings.extraStops === 0 ? (
                  "no plans to compare yet"
                ) : null}
                {data.savings.extraStops > 0 ? (
                  <>
                    {data.savings.plans > 0 ? " · " : null}
                    <span className="font-medium text-foreground">+{data.savings.extraStops}</span>{" "}
                    {data.savings.extraStops === 1 ? "stop" : "stops"} nearest-neighbour couldn&apos;t fit
                  </>
                ) : null}
              </>
            ) : (
              "per plan: clear the driver and vehicle filters"
            )
          }
        />
        <Tile
          label="Deliveries"
          value={t.delivered.toLocaleString("en-IN")}
          spark={s.delivered}
          sub={
            <>
              <span className={cn(t.failed > 0 && "text-status-failed")}>{formatPct(failed)} failed</span>
              {t.notAttempted > 0 ? ` · ${t.notAttempted.toLocaleString("en-IN")} not attempted` : null}
            </>
          }
        />
      </div>

      <div className="grid gap-6 xl:grid-cols-2">
        <Card
          title="Km planned vs actual"
          subtitle={`Daily, routes with GPS only${untracked > 0 ? ` (${plural(untracked, "route")} without GPS left out)` : ""}`}
        >
          {t.trackedRoutes > 0 ? (
            <LineChart
              label="Km planned vs actual, per day"
              unit="km"
              minY={0}
              series={[
                {
                  name: "Planned",
                  stroke: "stroke-chart-1",
                  swatch: "bg-chart-1",
                  points: plannedSeries(data.daily),
                },
                {
                  name: "Actual",
                  stroke: "stroke-chart-2",
                  swatch: "bg-chart-2",
                  dashed: true,
                  points: actualSeries(data.daily),
                },
              ]}
            />
          ) : (
            <p className="py-10 text-center text-sm text-muted-foreground">No GPS from drivers in this period yet.</p>
          )}
        </Card>
        <Card
          title="On-time %"
          subtitle="Daily, delivered stops with a time window (late within the grace counts as on time)"
        >
          {t.onTimeEligible > 0 ? (
            <LineChart
              label="On-time percentage, per day"
              unit="percent"
              minY={percentFloor(onTimeSeries(data.daily))}
              maxY={100}
              series={[
                {
                  name: "On time",
                  stroke: "stroke-chart-1",
                  swatch: "bg-chart-1",
                  points: onTimeSeries(data.daily),
                },
              ]}
            />
          ) : (
            <p className="py-10 text-center text-sm text-muted-foreground">
              No deliveries with a time window in this period.
            </p>
          )}
        </Card>
      </div>

      <div className="grid gap-6 xl:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
        <div className="space-y-6">
          {data.savings ? (
            <Card
              title="Km saved vs nearest-neighbour"
              subtitle="Per week, against the same stops planned nearest-first"
            >
              <ul className="flex h-48 items-end gap-3" aria-label="Km saved per week">
                {weeks.map((w) => (
                  <li
                    key={w.start}
                    className="flex h-full min-w-0 flex-1 flex-col items-center justify-end gap-1 text-center"
                  >
                    <span className="text-xs font-semibold tabular-nums">{km(w.savedM)} km</span>
                    <span
                      aria-hidden
                      className="w-full max-w-14 rounded-t bg-chart-1"
                      style={{
                        height: `${Math.max(2, (Math.max(0, w.savedM) / maxWeek) * 70)}%`,
                      }}
                    />
                    <span className="text-xs text-muted-foreground">{w.label}</span>
                    <span className="text-xs font-medium text-brand tabular-nums">{formatPct(w.percent)}</span>
                  </li>
                ))}
              </ul>
              <p className="mt-4 flex justify-between border-t pt-3 text-sm">
                <span className="text-muted-foreground">Total ({plural(data.savings.plans, "plan")})</span>
                <span className="font-semibold tabular-nums">{km(data.savings.distanceM)} km</span>
              </p>
              {data.savings.extraPlans > 0 ? (
                <p className="mt-2 text-xs text-muted-foreground">
                  Not in the km: {plural(data.savings.extraPlans, "plan")} that served{" "}
                  {plural(data.savings.extraStops, "more stop")} than nearest-neighbour could fit, so
                  their km aren&apos;t comparable.
                </p>
              ) : null}
            </Card>
          ) : null}
          <Card title="Why deliveries failed" subtitle={plural(t.failed, "failed stop")}>
            {data.failureReasons.length > 0 ? (
              <ul className="space-y-3">
                {data.failureReasons.map((f) => (
                  <li key={f.reason}>
                    <div className="flex justify-between text-sm">
                      <span>{FAILURE_REASON_LABELS[f.reason]}</span>
                      <span className="font-medium tabular-nums">{f.count.toLocaleString("en-IN")}</span>
                    </div>
                    <div className="mt-1 h-1.5 rounded-full bg-muted" aria-hidden>
                      <div
                        className="h-full rounded-full bg-status-failed"
                        style={{
                          width: `${(100 * f.count) / Math.max(1, t.failed)}%`,
                        }}
                      />
                    </div>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-sm text-muted-foreground">No failed deliveries.</p>
            )}
          </Card>
        </div>

        <Card
          title="By driver"
          subtitle="Actual vs planned compares the routes with GPS"
          action={
            <a href={`${exportBase}&by=driver`} download className="text-sm font-medium text-brand hover:underline">
              Export CSV
            </a>
          }
        >
          <div className="overflow-x-auto">
            <table className="w-full min-w-[640px] text-sm">
              <thead>
                <tr className="border-b text-left text-xs tracking-wider text-muted-foreground uppercase">
                  <th scope="col" className="py-2 pr-3 font-semibold">
                    Driver
                  </th>
                  <th scope="col" className="px-3 py-2 text-right font-semibold">
                    Routes
                  </th>
                  <th scope="col" className="px-3 py-2 text-right font-semibold">
                    Planned km
                  </th>
                  <th scope="col" className="px-3 py-2 text-right font-semibold">
                    Actual km
                  </th>
                  <th scope="col" className="px-3 py-2 text-right font-semibold">
                    Deviation
                  </th>
                  <th scope="col" className="px-3 py-2 text-right font-semibold">
                    Delivered
                  </th>
                  <th scope="col" className="px-3 py-2 text-right font-semibold">
                    Failed
                  </th>
                  <th scope="col" className="py-2 pl-3 text-right font-semibold">
                    On time
                  </th>
                </tr>
              </thead>
              <tbody>
                {data.drivers.map((d) => {
                  const dv = deviation(d);
                  return (
                    <tr key={d.driver?.id ?? "none"} className="border-b last:border-0">
                      <th scope="row" className="py-3 pr-3 text-left font-medium whitespace-nowrap">
                        {d.driver?.name ?? "No driver"}
                      </th>
                      <td className="px-3 py-3 text-right tabular-nums">{d.routes}</td>
                      <td className="px-3 py-3 text-right tabular-nums">{km(d.plannedDistanceM)}</td>
                      <td className="px-3 py-3 text-right tabular-nums">
                        {d.trackedRoutes > 0 ? km(d.actualDistanceM) : "–"}
                      </td>
                      <td
                        className={cn(
                          "px-3 py-3 text-right tabular-nums",
                          dv !== null && dv > 5 && "font-medium text-status-delayed",
                        )}
                      >
                        {dv === null ? "–" : signedPct(dv)}
                      </td>
                      <td className="px-3 py-3 text-right tabular-nums">{d.delivered.toLocaleString("en-IN")}</td>
                      <td className="px-3 py-3 text-right tabular-nums">{d.failed.toLocaleString("en-IN")}</td>
                      <td className="py-3 pl-3 text-right tabular-nums">{formatPct(onTimePct(d))}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </Card>
      </div>
    </div>
  );
}
