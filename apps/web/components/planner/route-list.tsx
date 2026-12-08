"use client";

import { useDraggable, useDroppable } from "@dnd-kit/core";
import type { DriverRef, PlanDetail, UnservedOrder } from "@routewise/shared";
import { routeStyle } from "@routewise/shared";
import {
  ArrowDownWideNarrow,
  CircleAlert,
  GripVertical,
  Info,
  Lock,
  MoreVertical,
  Route,
  TriangleAlert,
  UserRound,
} from "lucide-react";
import Link from "next/link";

import { EmptyState } from "@/components/rw/empty-state";
import { FloatingPanel } from "@/components/rw/floating-panel";
import { RouteChip } from "@/components/rw/route-chip";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSub,
  DropdownMenuSubContent,
  DropdownMenuSubTrigger,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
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
  routeProgress,
  type RouteSort,
  savingsExplainer,
  savingsText,
  sortRoutes,
  sortWarnings,
  UNSERVED_REASONS,
} from "@/lib/planner";
import { manualEditsText, type Move, routeProblems } from "@/lib/planner-edits";
import { cn } from "@/lib/utils";

/** Drop ids: a route row is "route:<routeId>", the unserved box "unserved". */
export const routeDropId = (routeId: string) => `route:${routeId}`;
export const UNSERVED_DROP = "unserved";
export const unservedDragId = (orderId: string) => `unserved:${orderId}`;

export function PlanSummaryLine({ plan }: { plan: PlanDetail }) {
  const saved = savingsText(plan);
  const edits = manualEditsText(plan);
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
      {edits ? (
        <span className="block text-xs font-medium text-status-delayed tabular-nums" data-testid="manual-edits">
          {edits}
        </span>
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

function DriverMenu({
  n,
  route,
  drivers,
  routes,
  published,
  onDriver,
}: {
  n: number;
  route: NumberedRoute["route"];
  drivers: DriverRef[];
  routes: NumberedRoute[];
  published: boolean;
  onDriver: (routeId: string, driverId: string | null) => void;
}) {
  const onRoute = new Map(
    routes.filter((r) => r.route.id !== route.id && r.route.driver).map((r) => [r.route.driver!.id, r.n]),
  );
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <button
          type="button"
          className="flex size-7 shrink-0 items-center justify-center rounded-lg text-muted-foreground hover:bg-muted"
          aria-label={`Driver for R${n}`}
          data-testid={`driver-menu-${n}`}
        >
          <UserRound aria-hidden className="size-4" />
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="max-h-80 w-56 overflow-y-auto">
        <DropdownMenuLabel>Driver for R{n}</DropdownMenuLabel>
        <DropdownMenuRadioGroup
          value={route.driver?.id ?? "none"}
          onValueChange={(v) => onDriver(route.id, v === "none" ? null : v)}
        >
          {published ? null : <DropdownMenuRadioItem value="none">No driver</DropdownMenuRadioItem>}
          {drivers.map((d) => (
            <DropdownMenuRadioItem key={d.id} value={d.id} disabled={onRoute.has(d.id)}>
              <span className="min-w-0 flex-1 truncate">{d.name}</span>
              {onRoute.has(d.id) ? (
                <span className="text-xs text-muted-foreground">on R{onRoute.get(d.id)}</span>
              ) : null}
            </DropdownMenuRadioItem>
          ))}
        </DropdownMenuRadioGroup>
        {!drivers.length ? (
          <p className="px-2 py-1.5 text-xs text-muted-foreground">No active drivers. Add them under Drivers.</p>
        ) : null}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

function RouteRow({
  n,
  route,
  selected,
  onSelect,
  editable,
  driverMenu,
  published = false,
}: NumberedRoute & {
  selected: boolean;
  onSelect: (id: string) => void;
  editable: boolean;
  driverMenu: React.ReactNode;
  /** Published: show how far the driver has got (#71). */
  published?: boolean;
}) {
  const { color } = routeStyle(n);
  const pct = loadPercent(route.load, route.capacity);
  const { setNodeRef, isOver } = useDroppable({
    id: routeDropId(route.id),
    data: { routeId: route.id },
    disabled: !editable,
  });
  const problems = routeProblems(route);
  const noDriver = !route.driver && route.stops.length > 0;
  return (
    <li
      ref={setNodeRef}
      // The driver button sits on the first line, so the second (registration, stops, km,
      // load) keeps the row's full width at 1024.
      className={cn(
        "relative rounded-lg hover:bg-muted/60",
        selected && "bg-brand-subtle ring-2 ring-brand-accent hover:bg-brand-subtle",
        isOver && "bg-brand-subtle ring-2 ring-brand",
      )}
      data-testid={`route-item-${n}`}
    >
      <button
        type="button"
        aria-pressed={selected}
        onClick={() => onSelect(route.id)}
        className="block w-full min-w-0 rounded-lg px-3 py-2 text-left outline-offset-2"
        data-testid={`route-row-${n}`}
      >
        <span className={cn("flex items-center gap-2", driverMenu && "pr-7")}>
          <RouteChip n={n} />
          <span className={cn("min-w-0 flex-1 truncate text-sm font-semibold", noDriver && "text-status-failed")}>
            {route.driver?.name ?? "No driver"}
          </span>
          {route.locked ? (
            <Lock aria-label="Edited by hand" role="img" className="size-3.5 shrink-0 text-muted-foreground" />
          ) : null}
          {problems.length ? (
            <TriangleAlert
              aria-label={problems.join(", ")}
              role="img"
              className="size-3.5 shrink-0 text-status-failed"
              data-testid="route-warning"
            />
          ) : null}
          {route.pathSource === "straight" ? <span className="text-[11px] text-muted-foreground">approx.</span> : null}
          <span className="text-sm font-medium tabular-nums">{formatDuration(route.plannedDurationS)}</span>
        </span>
        <span className="mt-0.5 flex items-center gap-2 text-xs text-muted-foreground tabular-nums">
          {/* Only the registration truncates: stops and km always show in full ("116 km"). */}
          <span className="flex min-w-0 flex-1 items-center">
            <span className="min-w-0 truncate">{route.vehicle.registrationNumber ?? "Van"}</span>
            <span className="shrink-0 whitespace-nowrap" data-testid="route-stops-km">
              &nbsp;· {plural(route.stops.length, "stop")} · {formatKm(route.plannedDistanceM)}
            </span>
          </span>
          <span className={cn("shrink-0", route.overCapacity > 0 && "font-semibold text-status-failed")}>
            <span className="sr-only">Load </span>
            {route.load} / {route.capacity}
          </span>
        </span>
        <span aria-hidden className="mt-1.5 block h-1 overflow-hidden rounded-full bg-muted">
          <span
            className={cn("block h-full rounded-full", route.overCapacity > 0 && "bg-status-failed")}
            style={{ width: `${pct}%`, backgroundColor: route.overCapacity > 0 ? undefined : color }}
          />
        </span>
        {published ? <ProgressLine route={route} /> : null}
      </button>
      {published ? <NotAttemptedLink route={route} /> : null}
      {driverMenu ? <span className="absolute top-0.5 right-0.5">{driverMenu}</span> : null}
    </li>
  );
}

const PROGRESS_STYLE = {
  not_started: "bg-status-completed-bg text-status-completed",
  on_the_road: "bg-brand-subtle text-brand",
  done: "bg-status-on-time-bg text-status-on-time",
} as const;

/** "2 not attempted": a link to those orders on the Orders page, to replan them (#80). Outside
 * the row's button (a link can't sit inside one). */
function NotAttemptedLink({ route }: { route: NumberedRoute["route"] }) {
  const p = routeProgress(route);
  if (!p.notAttempted) return null;
  return (
    <Link
      href={`/orders?tab=needs_replanning&fromRoute=${route.id}`}
      className="mx-3 mb-2 inline-flex rounded-full bg-status-delayed-bg px-2 py-0.5 text-xs font-semibold text-status-delayed underline-offset-2 hover:underline"
      title="The route ended before the driver got to these stops: replan their orders"
      data-testid="route-not-attempted"
    >
      {p.notAttempted} · Replan
    </Link>
  );
}

/** "On the road · 2 of 19 done" (failed stops count as done). */
function ProgressLine({ route }: { route: NumberedRoute["route"] }) {
  const p = routeProgress(route);
  return (
    <span className="mt-1.5 flex items-center gap-2 text-xs" data-testid="route-progress">
      <span className={cn("rounded-full px-2 py-0.5 font-semibold", PROGRESS_STYLE[p.state])}>{p.label}</span>
      {p.state !== "not_started" ? <span className="tabular-nums text-muted-foreground">{p.text}</span> : null}
    </span>
  );
}

function UnservedItem({
  order,
  routes,
  editable,
  onMove,
}: {
  order: UnservedOrder;
  routes: NumberedRoute[];
  editable: boolean;
  onMove: (m: Move) => void;
}) {
  const canPlace = editable && !!order.location;
  const { attributes, listeners, setNodeRef, setActivatorNodeRef, isDragging } = useDraggable({
    id: unservedDragId(order.orderId),
    data: { orderId: order.orderId, routeId: null },
    disabled: !canPlace,
  });
  const name = order.customerName ?? order.externalRef;
  return (
    <li
      ref={setNodeRef}
      className={cn("flex items-center gap-1.5 rounded-md bg-background/70 px-2 py-1.5", isDragging && "opacity-40")}
      data-testid="unserved-order"
    >
      {canPlace ? (
        <button
          type="button"
          ref={setActivatorNodeRef}
          {...attributes}
          {...listeners}
          className="flex h-7 w-5 shrink-0 cursor-grab touch-none items-center justify-center rounded text-muted-foreground hover:bg-muted"
          aria-label={`Drag ${name}`}
        >
          <GripVertical aria-hidden className="size-4" />
        </button>
      ) : null}
      <span className="min-w-0 flex-1">
        <span className="block truncate font-medium">{name}</span>
        <span className="block truncate text-muted-foreground">
          {order.externalRef} · {order.area || "No area"}
        </span>
      </span>
      <span className="shrink-0 text-right text-status-delayed">{UNSERVED_REASONS[order.reason]}</span>
      {canPlace && routes.length ? (
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <button
              type="button"
              className="flex size-7 shrink-0 items-center justify-center rounded text-muted-foreground hover:bg-muted"
              aria-label={`Actions for ${name}`}
            >
              <MoreVertical aria-hidden className="size-4" />
            </button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            <DropdownMenuSub>
              <DropdownMenuSubTrigger>Add to route</DropdownMenuSubTrigger>
              <DropdownMenuSubContent className="max-h-72 overflow-y-auto">
                {routes.map((r) => (
                  <DropdownMenuItem
                    key={r.route.id}
                    onSelect={() => onMove({ orderId: order.orderId, toRouteId: r.route.id, toIndex: r.route.stops.length })}
                  >
                    <RouteChip n={r.n} />
                    {r.route.driver?.name ?? r.route.vehicle.registrationNumber ?? "Van"}
                  </DropdownMenuItem>
                ))}
              </DropdownMenuSubContent>
            </DropdownMenuSub>
          </DropdownMenuContent>
        </DropdownMenu>
      ) : null}
    </li>
  );
}

function Unserved({
  plan,
  routes,
  editable,
  onMove,
}: {
  plan: PlanDetail;
  routes: NumberedRoute[];
  editable: boolean;
  onMove: (m: Move) => void;
}) {
  const { setNodeRef, isOver } = useDroppable({ id: UNSERVED_DROP, disabled: !editable });
  if (!plan.unservedOrders.length && !editable) return null;
  const reasons = [...new Set(plan.unservedOrders.map((u) => UNSERVED_REASONS[u.reason]))];
  if (!plan.unservedOrders.length) {
    // Somewhere to drop a stop to take it off its route.
    return (
      <div
        ref={setNodeRef}
        className={cn(
          "shrink-0 rounded-lg border border-dashed border-border px-3 py-2 text-xs text-muted-foreground",
          isOver && "border-brand bg-brand-subtle text-brand",
        )}
        data-testid="unserved-drop"
      >
        All orders are on a route. Drop a stop here to take it off.
      </div>
    );
  }
  return (
    <details
      ref={setNodeRef}
      className={cn("group shrink-0 rounded-lg bg-status-delayed-bg text-status-delayed", isOver && "ring-2 ring-brand")}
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
          <UnservedItem key={u.orderId} order={u} routes={routes} editable={editable} onMove={onMove} />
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
  editable = false,
  drivers = [],
  onMove = () => {},
  onDriver = () => {},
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
  editable?: boolean;
  drivers?: DriverRef[];
  onMove?: (m: Move) => void;
  onDriver?: (routeId: string, driverId: string | null) => void;
}) {
  const published = plan?.status === "published";
  const driversEditable = !!plan && !plan.viewOnly && (plan.status === "ready" || published);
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
              <RouteRow
                key={r.route.id}
                {...r}
                selected={r.route.id === selectedId}
                onSelect={onSelect}
                editable={editable}
                published={published}
                driverMenu={
                  driversEditable ? (
                    <DriverMenu
                      n={r.n}
                      route={r.route}
                      drivers={drivers}
                      routes={routes}
                      published={published}
                      onDriver={onDriver}
                    />
                  ) : null
                }
              />
            ))}
          </ul>
        </>
      )}
      {plan && routes.length ? (
        <Unserved plan={plan} routes={routes} editable={editable} onMove={onMove} />
      ) : null}
    </FloatingPanel>
  );
}
