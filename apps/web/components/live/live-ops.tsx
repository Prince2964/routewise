"use client";

import type { LatLng, LivePosition, PlanDetail, PlanProgress } from "@routewise/shared";
import { routeStyle } from "@routewise/shared";
import { FlaskConical, Truck } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { type RefObject, useEffect, useMemo, useRef, useState } from "react";

import { AlertsPanel, AlertsPill } from "@/components/live/alerts-panel";
import { KpiRibbon } from "@/components/live/kpi-ribbon";
import { type LiveDeps, type LiveStatus, useLivePositions } from "@/components/live/use-live-positions";
import { pollProgress } from "@/components/planner/plan-progress";
import { PlannerMap, type VanMarker } from "@/components/planner/planner-map";
import { useProgressRefresh } from "@/components/planner/use-progress-refresh";
import { FloatingPanel } from "@/components/rw/floating-panel";
import { Button } from "@/components/ui/button";
import { computeAlerts } from "@/lib/alerts";
import { formatDay, plural } from "@/lib/format";
import { computeKpis } from "@/lib/kpis";
import { isStale, lastSeen } from "@/lib/live";
import { type NumberedRoute, numberRoutes, routeProgress, withProgress } from "@/lib/planner";
import { cn } from "@/lib/utils";

const STATUS_PILL: Record<LiveStatus, { label: string; className: string }> = {
  live: { label: "Live", className: "bg-status-on-time-bg text-status-on-time" },
  connecting: { label: "Connecting", className: "bg-status-completed-bg text-status-completed" },
  reconnecting: { label: "Reconnecting", className: "bg-status-delayed-bg text-status-delayed" },
};

export function LivePill({ status }: { status: LiveStatus }) {
  const s = STATUS_PILL[status];
  return (
    <span
      className={cn("inline-flex h-[22px] items-center gap-1.5 rounded-full px-2 text-xs font-medium", s.className)}
      data-testid="live-status"
      role="status"
    >
      <span aria-hidden className={cn("size-1.5 rounded-full bg-current", status === "live" && "animate-pulse")} />
      {s.label}
    </span>
  );
}

/** Re-render every `ms` so "2 min ago" and staleness stay current. */
function useNow(ms: number): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), ms);
    return () => clearInterval(t);
  }, [ms]);
  return now;
}

/** The newest position for a route: its driver's, if it's on this route (or not tied to one). */
export function positionFor(route: NumberedRoute["route"], positions: Record<string, LivePosition>) {
  const p = route.driver ? positions[route.driver.id] : undefined;
  if (!p) return null;
  return p.routeId === null || p.routeId === route.id ? p : null;
}

const HEAD_GAP_PX = 16; // gap-4

/** Whether the KPI ribbon fits whole beside the title, left of the top-right cluster (#86):
 * there from wide screens, on its own row below otherwise (never squeezed: it cut "DELIVE…" at
 * 1600px). Measured, as the title's and the cluster's widths vary. */
function useFitsBeside(
  row: RefObject<HTMLElement | null>,
  title: RefObject<HTMLElement | null>,
  ribbon: RefObject<HTMLElement | null>,
  shown: boolean,
): boolean {
  const [beside, setBeside] = useState(false);
  useEffect(() => {
    const r = row.current;
    const t = title.current;
    const k = ribbon.current;
    if (!shown || !r || !t || !k) return;
    const measure = () => {
      const cluster = parseFloat(getComputedStyle(r).getPropertyValue("--cluster-space")) || 0;
      setBeside(r.clientWidth - cluster - t.offsetWidth - HEAD_GAP_PX >= k.scrollWidth);
    };
    measure();
    const ro = new ResizeObserver(measure);
    for (const el of [r, t, k, document.querySelector('[data-testid="top-cluster"]')]) if (el) ro.observe(el);
    return () => ro.disconnect();
  }, [row, title, ribbon, shown]);
  return beside;
}

export function LiveOps({
  date,
  depot,
  plan: initial,
  live,
  practiceHref = null,
}: {
  date: string;
  depot: { id: string; name: string; location: LatLng };
  plan: PlanDetail | null;
  /** The public demo (#20): the practice plan visitors may change. */
  practiceHref?: string | null;
  /** Tests: a fake ticket and socket. */
  live?: LiveDeps;
}) {
  const router = useRouter();
  const { positions, status } = useLivePositions(live);
  const now = useNow(15_000);
  const [progress, setProgress] = useState<PlanProgress | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);

  useProgressRefresh(initial?.status === "published", () => {
    void pollProgress(initial, router.refresh, setProgress);
  });
  const plan = useMemo(() => withProgress(initial, progress), [initial, progress]);
  const routes = useMemo(() => numberRoutes(plan?.routesDetail ?? []), [plan]);

  const vans = useMemo<VanMarker[]>(
    () =>
      routes.flatMap(({ n, route }) => {
        const p = positionFor(route, positions);
        if (!p) return [];
        const style = routeStyle(n);
        return [
          {
            id: p.driverId,
            location: p.location,
            label: `R${n}`,
            color: style.color,
            onColor: style.onColor,
            stale: isStale(p.time, now),
            title: `R${n} · ${route.driver?.name ?? ""} · seen ${lastSeen(p.time, now)}`,
          },
        ];
      }),
    [routes, positions, now],
  );
  const onTheRoad = routes.filter(({ route }) => route.status === "in_progress").length;
  // Where the vans on the road are (routes in progress with a position).
  const roadVans = routes.flatMap(({ route }) => {
    const p = route.status === "in_progress" ? positionFor(route, positions) : null;
    return p ? [p.location] : [];
  });
  const [focus, setFocus] = useState<{ points: LatLng[] } | null>(null);
  const kpis = useMemo(
    () =>
      plan
        ? computeKpis({ routes: plan.routesDetail, date, now, graceMinutes: plan.lateGraceMinutes ?? 0 })
        : null,
    [plan, date, now],
  );
  const headRow = useRef<HTMLDivElement>(null);
  const headTitle = useRef<HTMLElement>(null);
  const ribbon = useRef<HTMLElement>(null);
  const beside = useFitsBeside(headRow, headTitle, ribbon, kpis !== null);
  const [dismissed, setDismissed] = useState<ReadonlySet<string>>(new Set());
  const [alertsOpen, setAlertsOpen] = useState(false);
  const alerts = useMemo(
    () =>
      computeAlerts({
        routes,
        positionOf: (route) => positionFor(route, positions),
        depot: depot.location,
        date,
        now,
      }).filter((a) => !dismissed.has(a.id)),
    [routes, positions, depot.location, date, now, dismissed],
  );

  /** Select a route and fly to its van. */
  const showRoute = (route: NumberedRoute["route"]) => {
    setSelectedId(route.id);
    const p = positionFor(route, positions);
    if (p) setFocus({ points: [p.location] });
  };
  /** A row: select its route and fly to its van; again: unselect. */
  const pickRoute = (route: NumberedRoute["route"]) => {
    if (selectedId === route.id) return setSelectedId(null);
    showRoute(route);
  };

  return (
    <>
      <div className="fixed inset-0">
        <PlannerMap
          routes={routes}
          selectedId={selectedId}
          depot={{ name: depot.name, location: depot.location }}
          unserved={[]}
          onSelect={(id) => setSelectedId((s) => (s === id ? null : id))}
          vans={vans}
          focus={focus}
        />
      </div>

      <div className="pointer-events-none relative flex h-full flex-col gap-4">
        <div
          ref={headRow}
          data-kpis-beside={beside ? "" : undefined}
          className={cn(
            "flex min-w-0 gap-4",
            beside ? "flex-row items-start pr-[var(--cluster-space)]" : "flex-col",
          )}
        >
          <FloatingPanel
            ref={headTitle}
            data-map-avoid="top"
            className={cn(
              "pointer-events-auto flex min-w-0 flex-wrap items-center gap-3 self-start px-4 py-2.5",
              beside ? "max-w-full" : "max-w-[calc(100%-var(--cluster-space))]",
            )}
          >
            <div>
              <div className="flex items-center gap-2">
                <h1 className="text-[22px] leading-7 font-extrabold tracking-[-0.02em]">Live Ops</h1>
                <LivePill status={status} />
              </div>
              <p className="text-sm text-muted-foreground">
                {depot.name} · {formatDay(date)}
              </p>
            </div>
            <Button
              variant="outline"
              size="sm"
              data-testid="show-all-vans"
              disabled={roadVans.length === 0}
              title={roadVans.length === 0 ? "No van on the road has sent its location yet" : undefined}
              onClick={() => {
                setSelectedId(null);
                setFocus({ points: roadVans });
              }}
            >
              <Truck aria-hidden />
              Show all vans
            </Button>
            {practiceHref ? (
              <Button asChild variant="outline" size="sm" data-testid="practice-plan-link">
                <Link href={practiceHref}>
                  <FlaskConical aria-hidden />
                  Practice planning →
                </Link>
              </Button>
            ) : null}
            {plan ? <AlertsPill count={alerts.length} open={alertsOpen} onToggle={() => setAlertsOpen((o) => !o)} /> : null}
          </FloatingPanel>
          {kpis ? <KpiRibbon ref={ribbon} kpis={kpis} /> : null}
        </div>
        <div className="relative flex min-h-0 flex-1 items-start">
          <FloatingPanel
            data-map-avoid="left"
            aria-labelledby="live-routes-title"
            className="pointer-events-auto flex max-h-full min-h-0 w-full flex-col md:w-[340px]"
          >
            <header className="flex items-center gap-2 border-b border-border px-4 py-3">
              <h2 id="live-routes-title" className="text-base font-semibold">
                Routes
              </h2>
              {plan ? (
                <span className="rounded-full bg-muted px-2 text-xs leading-[22px] text-muted-foreground" data-testid="on-the-road">
                  {onTheRoad} on the road
                </span>
              ) : null}
            </header>
            {!plan ? (
              <div className="px-4 py-6 text-sm" data-testid="live-empty">
                <p className="font-medium">No published plan for today</p>
                <p className="mt-1 text-muted-foreground">
                  Publish today&apos;s plan in the Route Planner. Vans appear here once their drivers start.
                </p>
              </div>
            ) : (
              <ul className="min-h-0 flex-1 space-y-2 overflow-y-auto p-3">
                {routes.map(({ n, route }) => (
                  <LiveRouteRow
                    key={route.id}
                    n={n}
                    route={route}
                    position={positionFor(route, positions)}
                    now={now}
                    selected={route.id === selectedId}
                    onSelect={() => pickRoute(route)}
                  />
                ))}
              </ul>
            )}
            {plan ? (
              <p className="border-t border-border px-4 py-2 text-xs text-muted-foreground">
                {plural(routes.length, "route")} · positions update as drivers move
              </p>
            ) : null}
          </FloatingPanel>
          {plan ? (
            <AlertsPanel
              alerts={alerts}
              now={now}
              open={alertsOpen}
              onPick={(a) => {
                const r = routes.find(({ route }) => route.id === a.routeId);
                if (r) showRoute(r.route);
              }}
              onDismiss={(a) => setDismissed((d) => new Set(d).add(a.id))}
            />
          ) : null}
        </div>
      </div>
    </>
  );
}

function LiveRouteRow({
  n,
  route,
  position,
  now,
  selected,
  onSelect,
}: {
  n: number;
  route: NumberedRoute["route"];
  position: LivePosition | null;
  now: number;
  selected: boolean;
  onSelect: () => void;
}) {
  const style = routeStyle(n);
  const progress = routeProgress(route);
  const pct = progress.total ? Math.round((progress.done / progress.total) * 100) : 0;
  const stale = position ? isStale(position.time, now) : false;
  const seen = position
    ? `Seen ${lastSeen(position.time, now)}`
    : route.status === "in_progress"
      ? "No location yet"
      : null;
  return (
    <li>
      <button
        type="button"
        onClick={onSelect}
        aria-pressed={selected}
        data-testid="live-route"
        data-route-id={route.id}
        className={cn(
          "w-full rounded-lg border border-border bg-background p-3 text-left transition-colors hover:bg-muted/60",
          selected && "ring-2 ring-brand",
        )}
      >
        <div className="flex items-center gap-2">
          <span
            className="flex h-[22px] min-w-[26px] items-center justify-center rounded-md px-1 text-xs font-bold"
            style={{ backgroundColor: style.color, color: style.onColor }}
          >
            R{n}
          </span>
          <span className="min-w-0 flex-1 truncate font-semibold">{route.driver?.name ?? "No driver"}</span>
          <span className="text-xs text-muted-foreground">{progress.label}</span>
        </div>
        <div className="mt-1 flex items-center justify-between gap-2 text-sm">
          <span className="truncate font-mono text-muted-foreground">{route.vehicle.registrationNumber ?? "—"}</span>
          {seen ? (
            <span
              className={cn("shrink-0 text-xs", stale || !position ? "text-status-delayed" : "text-status-on-time")}
              data-testid="last-seen"
            >
              {seen}
            </span>
          ) : null}
        </div>
        <div className="mt-2 flex items-center gap-2">
          <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-muted" aria-hidden>
            <div className="h-full rounded-full" style={{ width: `${pct}%`, backgroundColor: style.color }} />
          </div>
          <span className="text-xs text-muted-foreground tabular-nums">
            {progress.done}/{progress.total}
          </span>
        </div>
      </button>
    </li>
  );
}
