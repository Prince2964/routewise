"use client";

import type { PlanDetail } from "@routewise/shared";
import { routeStyle } from "@routewise/shared";
import { ArrowDownWideNarrow, CircleAlert, Info, Route, TriangleAlert } from "lucide-react";
import Link from "next/link";

import { EmptyState } from "@/components/rw/empty-state";
import { FloatingPanel } from "@/components/rw/floating-panel";
import { RouteChip } from "@/components/rw/route-chip";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { formatDay, plural } from "@/lib/format";
import {
  formatDuration,
  formatKm,
  formatTotalTime,
  loadPercent,
  type NumberedRoute,
  ROUTE_SORTS,
  type RouteSort,
  savingsExplainer,
  savingsText,
  sortRoutes,
  sortWarnings,
  UNSERVED_REASONS,
} from "@/lib/planner";
import { cn } from "@/lib/utils";

export function PlanSummaryLine({ plan }: { plan: PlanDetail }) {
  const saved = savingsText(plan);
  return (
    <p className="text-sm leading-5" data-testid="plan-summary">
      <span className="font-semibold tabular-nums">
        {plural(plan.orders, "order")}
        {plan.totalDistanceM !== null ? ` · ${formatKm(plan.totalDistanceM)}` : ""}
        {plan.totalDurationS !== null ? ` · ${formatTotalTime(plan.totalDurationS)}` : ""}
        {` · ${plural(plan.routes, "van")}`}
      </span>
      {saved ? (
        <>
          {" · "}
          <span className="font-semibold text-brand" data-testid="plan-savings">
            {saved}
          </span>
          <span className="flex items-center gap-1 text-xs text-muted-foreground">
            vs nearest-neighbour planning
            <Tooltip>
              <TooltipTrigger asChild>
                <button
                  type="button"
                  className="-m-1.5 inline-flex size-7 items-center justify-center rounded-full hover:bg-muted"
                  aria-label="How savings are calculated"
                >
                  <Info aria-hidden className="size-3.5" />
                </button>
              </TooltipTrigger>
              <TooltipContent className="max-w-72" data-testid="savings-tooltip">
                {savingsExplainer(plan.costPerKmPaise, plan.costPerVehicleDayPaise)}
              </TooltipContent>
            </Tooltip>
          </span>
        </>
      ) : null}
    </p>
  );
}

function Warnings({ plan }: { plan: PlanDetail }) {
  if (!plan.warnings.length) return null;
  return (
    <ul className="space-y-1.5" aria-label="Plan warnings">
      {sortWarnings(plan.warnings).map((w) => (
        <li
          key={w.code}
          className={cn(
            "flex items-start gap-2 rounded-lg px-3 py-2 text-xs leading-4 font-medium",
            w.level === "high"
              ? "bg-status-delayed-bg text-status-delayed"
              : "bg-muted text-muted-foreground",
          )}
          data-testid={`warning-${w.code}`}
        >
          {w.level === "high" ? (
            <TriangleAlert aria-hidden className="mt-px size-3.5 shrink-0" />
          ) : (
            <Info aria-hidden className="mt-px size-3.5 shrink-0" />
          )}
          {w.message}
        </li>
      ))}
    </ul>
  );
}

function RouteRow({
  n,
  route,
  selected,
  onSelect,
}: NumberedRoute & { selected: boolean; onSelect: (id: string) => void }) {
  const { color } = routeStyle(n);
  const pct = loadPercent(route.load, route.capacity);
  return (
    <li>
      <button
        type="button"
        aria-pressed={selected}
        onClick={() => onSelect(route.id)}
        className={cn(
          "w-full rounded-lg px-3 py-2 text-left outline-offset-2 hover:bg-muted/60",
          selected && "bg-brand-subtle ring-2 ring-brand-accent hover:bg-brand-subtle",
        )}
        data-testid={`route-row-${n}`}
      >
        <span className="flex items-center gap-2">
          <RouteChip n={n} />
          <span className="min-w-0 flex-1 truncate text-sm font-semibold">
            {route.driver?.name ?? "No driver"}
          </span>
          {route.pathSource === "straight" ? (
            <span className="text-[11px] text-muted-foreground">approx.</span>
          ) : null}
          <span className="text-sm font-medium tabular-nums">{formatDuration(route.plannedDurationS)}</span>
        </span>
        <span className="mt-0.5 flex items-center gap-2 text-xs text-muted-foreground tabular-nums">
          <span className="min-w-0 flex-1 truncate">
            {route.vehicle.registrationNumber ?? "Van"} · {plural(route.stops.length, "stop")} ·{" "}
            {formatKm(route.plannedDistanceM)}
          </span>
          <span>
            <span className="sr-only">Load </span>
            {route.load} / {route.capacity}
          </span>
        </span>
        <span aria-hidden className="mt-1.5 block h-1 overflow-hidden rounded-full bg-muted">
          <span className="block h-full rounded-full" style={{ width: `${pct}%`, backgroundColor: color }} />
        </span>
      </button>
    </li>
  );
}

function Unserved({ plan }: { plan: PlanDetail }) {
  if (!plan.unservedOrders.length) return null;
  const reasons = [...new Set(plan.unservedOrders.map((u) => UNSERVED_REASONS[u.reason]))];
  return (
    <details
      className="group shrink-0 rounded-lg bg-status-delayed-bg text-status-delayed"
      data-testid="unserved"
    >
      <summary className="flex cursor-pointer list-none items-start gap-2 px-3 py-2.5 text-xs leading-4">
        <CircleAlert aria-hidden className="mt-px size-4 shrink-0" />
        <span className="flex-1">
          <span className="font-semibold">{plural(plan.unservedOrders.length, "order")} unserved</span>
          {" · "}
          {reasons.join(", ")}
        </span>
        <span className="font-semibold group-open:hidden">Review</span>
        <span className="hidden font-semibold group-open:inline">Hide</span>
      </summary>
      <ul
        className="max-h-48 space-y-1 overflow-y-auto px-3 pb-2.5 text-xs text-foreground"
        tabIndex={0}
        aria-label="Unserved orders"
      >
        {plan.unservedOrders.map((u) => (
          <li key={u.orderId} className="flex gap-2 rounded-md bg-background/70 px-2 py-1.5">
            <span className="min-w-0 flex-1">
              <span className="font-medium">{u.customerName ?? u.externalRef}</span>
              <span className="block truncate text-muted-foreground">
                {u.externalRef} · {u.area || "No area"}
              </span>
            </span>
            <span className="shrink-0 text-right text-status-delayed">{UNSERVED_REASONS[u.reason]}</span>
          </li>
        ))}
      </ul>
    </details>
  );
}

export function RouteList({
  className,
  plan,
  routes,
  sort,
  onSort,
  selectedId,
  onSelect,
  ordersForDate,
  busy,
}: {
  className?: string;
  plan: PlanDetail | null;
  routes: NumberedRoute[];
  sort: RouteSort;
  onSort: (s: RouteSort) => void;
  selectedId: string | null;
  onSelect: (id: string) => void;
  ordersForDate: number;
  busy: boolean;
}) {
  const sorted = sortRoutes(routes, sort);
  let empty: React.ReactNode = null;
  if (!plan || !routes.length) {
    const date = plan?.date;
    empty =
      plan?.status === "failed" ? (
        <EmptyState icon={CircleAlert} title="Optimization failed" description={plan.error ?? "Try again."} />
      ) : !plan && ordersForDate === 0 ? (
        <EmptyState
          icon={Route}
          title="No orders for this day"
          description="Upload the day's orders, then optimize them into routes for your vans."
          action={
            <Link href="/orders?upload=new" className="text-sm font-medium text-brand hover:underline">
              Upload orders
            </Link>
          }
        />
      ) : (
        <EmptyState
          icon={Route}
          title={busy ? "Optimizing…" : "Not optimized yet"}
          description={
            plan?.optimizedAt
              ? `No routes: none of the ${plural(plan.orders, "order")} fit a van.`
              : `${plural(plan?.orders ?? ordersForDate, "order")}${date ? ` for ${formatDay(date)}` : ""}. Press Optimize to plan routes for the depot's vans.`
          }
        />
      );
  }

  return (
    <FloatingPanel
      className={cn("flex min-h-0 flex-col gap-3 overflow-hidden p-4", className)}
      data-map-avoid="left"
      aria-label="Routes"
    >
      {plan && routes.length ? <PlanSummaryLine plan={plan} /> : null}
      {plan ? <Warnings plan={plan} /> : null}
      {empty ?? (
        <>
          <div className="flex items-center justify-between border-t border-border pt-3">
            <h2 className="flex items-center gap-2 text-[13px] font-semibold tracking-wide uppercase">
              Routes
              <span className="rounded-full bg-muted px-2 text-xs tabular-nums">{routes.length}</span>
            </h2>
            <Select value={sort} onValueChange={(v) => onSort(v as RouteSort)}>
              <SelectTrigger size="sm" className="h-8 w-auto gap-1.5 border-0 shadow-none" aria-label="Sort routes">
                <ArrowDownWideNarrow aria-hidden className="size-3.5" />
                <SelectValue />
              </SelectTrigger>
              <SelectContent position="popper">
                {Object.entries(ROUTE_SORTS).map(([k, label]) => (
                  <SelectItem key={k} value={k}>
                    By {label.toLowerCase()}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <ul className="-mx-1 min-h-0 flex-1 space-y-1 overflow-y-auto px-1 py-1" data-testid="route-list">
            {sorted.map((r) => (
              <RouteRow key={r.route.id} {...r} selected={r.route.id === selectedId} onSelect={onSelect} />
            ))}
          </ul>
        </>
      )}
      {plan ? <Unserved plan={plan} /> : null}
    </FloatingPanel>
  );
}
