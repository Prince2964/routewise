"use client";

import { useDroppable } from "@dnd-kit/core";
import { SortableContext, useSortable, verticalListSortingStrategy } from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import type { PlanRoute, RouteStop } from "@routewise/shared";
import { routeStyle } from "@routewise/shared";
import {
  ArrowUpDown,
  Banknote,
  Camera,
  CameraOff,
  Check,
  Clock,
  GripVertical,
  Lock,
  MoreVertical,
  ShieldAlert,
  ShieldCheck,
  ShieldOff,
  TriangleAlert,
  X,
} from "lucide-react";
import { Fragment } from "react";

import { FloatingPanel } from "@/components/rw/floating-panel";
import { RouteChip } from "@/components/rw/route-chip";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuSub,
  DropdownMenuSubContent,
  DropdownMenuSubTrigger,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { clock, plural, timeWindow } from "@/lib/format";
import { formatDuration, formatKm, type NumberedRoute, stopOutcome } from "@/lib/planner";
import { lateText, type Move, routeProblems } from "@/lib/planner-edits";
import { cn } from "@/lib/utils";

/** Drag ids: stops are "stop:<orderId>", lists "stops:<routeId>". */
export const stopDragId = (orderId: string) => `stop:${orderId}`;
export const stopsDropId = (routeId: string) => `stops:${routeId}`;

function DropHere() {
  return (
    <li aria-hidden className="relative flex h-5 items-center" data-testid="drop-here">
      <span className="h-0.5 flex-1 rounded-full bg-brand" />
      <span className="absolute left-1/2 -translate-x-1/2 rounded-full bg-brand px-2 text-[10px] font-bold tracking-wide text-white uppercase">
        Drop here
      </span>
    </li>
  );
}

function StopCard({
  stop,
  index,
  count,
  n,
  routeId,
  routes,
  editable,
  onMove,
}: {
  stop: RouteStop;
  index: number;
  count: number;
  n: number;
  routeId: string;
  routes: NumberedRoute[];
  editable: boolean;
  onMove: (m: Move) => void;
}) {
  const { color, onColor } = routeStyle(n);
  const { attributes, listeners, setNodeRef, setActivatorNodeRef, transform, transition, isDragging } = useSortable({
    id: stopDragId(stop.orderId),
    data: { orderId: stop.orderId, routeId, index },
    disabled: !editable,
  });
  const late = lateText(stop);
  const name = stop.customerName ?? stop.externalRef;
  const pending = stop.plannedArrivalS === null;
  return (
    <li
      ref={setNodeRef}
      style={{ transform: CSS.Translate.toString(transform), transition }}
      className={cn(
        "min-w-0 rounded-lg bg-background/70 px-2 py-2",
        isDragging && "opacity-40",
        stop.lateness === "late" && "ring-1 ring-status-failed/50",
      )}
      data-testid="stop"
      data-order-id={stop.orderId}
    >
      <div className="flex min-w-0 items-start gap-1.5">
        {editable ? (
          <button
            type="button"
            ref={setActivatorNodeRef}
            {...attributes}
            {...listeners}
            className="-my-1 flex h-7 w-5 shrink-0 cursor-grab touch-none items-center justify-center rounded text-muted-foreground hover:bg-muted active:cursor-grabbing"
            aria-label={`Drag ${name}`}
            data-testid="drag-handle"
          >
            <GripVertical aria-hidden className="size-4" />
          </button>
        ) : null}
        <span
          className="mt-px flex size-5 shrink-0 items-center justify-center rounded-full text-[11px] font-bold tabular-nums"
          style={{ backgroundColor: color, color: onColor }}
        >
          {stop.sequence}
        </span>
        <span className="min-w-0 flex-1">
          <span className="block truncate text-sm font-semibold">{name}</span>
          <span className="block truncate text-xs text-muted-foreground">
            {stop.externalRef}
            {stop.area ? ` · ${stop.area}` : ""}
          </span>
        </span>
        {pending ? (
          <span className="shrink-0 text-xs text-muted-foreground" data-testid="stop-eta">
            …
          </span>
        ) : (
          // Times always show in full; the name and address truncate instead.
          <span
            className="shrink-0 text-xs font-semibold whitespace-nowrap text-brand tabular-nums"
            data-testid="stop-eta"
          >
            <span className="sr-only">Arrives </span>
            {clock(stop.plannedArrivalS!)}
          </span>
        )}
        {editable ? (
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <button
                type="button"
                className="-my-1 -mr-1 flex size-7 shrink-0 items-center justify-center rounded text-muted-foreground hover:bg-muted"
                aria-label={`Actions for ${name}`}
                data-testid="stop-menu"
              >
                <MoreVertical aria-hidden className="size-4" />
              </button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              <DropdownMenuItem
                disabled={index === 0}
                onSelect={() => onMove({ orderId: stop.orderId, toRouteId: routeId, toIndex: index - 1 })}
              >
                Move up
              </DropdownMenuItem>
              <DropdownMenuItem
                disabled={index === count - 1}
                onSelect={() => onMove({ orderId: stop.orderId, toRouteId: routeId, toIndex: index + 1 })}
              >
                Move down
              </DropdownMenuItem>
              {routes.length > 1 ? (
                <DropdownMenuSub>
                  <DropdownMenuSubTrigger>Move to route</DropdownMenuSubTrigger>
                  <DropdownMenuSubContent className="max-h-72 overflow-y-auto">
                    {routes
                      .filter((r) => r.route.id !== routeId)
                      .map((r) => (
                        <DropdownMenuItem
                          key={r.route.id}
                          onSelect={() =>
                            onMove({ orderId: stop.orderId, toRouteId: r.route.id, toIndex: r.route.stops.length })
                          }
                        >
                          <RouteChip n={r.n} />
                          {r.route.driver?.name ?? r.route.vehicle.registrationNumber ?? "Van"}
                        </DropdownMenuItem>
                      ))}
                  </DropdownMenuSubContent>
                </DropdownMenuSub>
              ) : null}
              <DropdownMenuSeparator />
              <DropdownMenuItem
                variant="destructive"
                onSelect={() => onMove({ orderId: stop.orderId, toRouteId: null, toIndex: 0 })}
              >
                Remove from route
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        ) : null}
      </div>
      <div className={cn("mt-1 flex flex-wrap gap-2 text-[11px] tabular-nums", editable ? "pl-[3.25rem]" : "pl-7")}>
        <span className="rounded bg-muted px-1.5 py-px text-muted-foreground">
          {timeWindow(stop.timeWindowStartS, stop.timeWindowEndS)}
        </span>
        <span className="text-muted-foreground">{plural(stop.demand, "unit")}</span>
        {late ? (
          <span
            className={cn(
              "rounded px-1.5 py-px font-semibold",
              stop.lateness === "late"
                ? "bg-status-failed-bg text-status-failed"
                : "bg-status-delayed-bg text-status-delayed",
            )}
            data-testid="stop-late"
          >
            {late}
          </span>
        ) : null}
      </div>
      <Outcome stop={stop} indent={editable ? "pl-[3.25rem]" : "pl-7"} />
    </li>
  );
}

/** What the driver recorded (#71): "Delivered 14:05", "Failed · Customer refused · 14:05". */
function Outcome({ stop, indent }: { stop: RouteStop; indent: string }) {
  const o = stopOutcome(stop);
  if (!o) return null;
  const good = o.kind === "delivered";
  const Icon = good ? Check : X;
  return (
    <div className={cn("mt-1 flex flex-wrap items-center gap-2 text-[11px] tabular-nums", indent)} data-testid="stop-outcome">
      <span
        className={cn(
          "inline-flex items-center gap-1 rounded px-1.5 py-px font-semibold",
          good
            ? "bg-status-on-time-bg text-status-on-time"
            : o.kind === "failed"
              ? "bg-status-failed-bg text-status-failed"
              : o.kind === "not_attempted"
                ? "bg-status-delayed-bg text-status-delayed"
                : "bg-status-completed-bg text-status-completed",
        )}
      >
        <Icon aria-hidden className="size-3" />
        {o.label}
        {o.reason ? <span className="font-normal">· {o.reason}</span> : null}
        {o.time ? <span className="font-normal">· {o.time}</span> : null}
      </span>
      {o.photoUrl ? (
        <a
          href={o.photoUrl}
          target="_blank"
          rel="noopener noreferrer"
          className="inline-flex items-center gap-1 rounded px-1 py-px font-semibold text-brand underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-ring"
          aria-label={`Delivery photo, stop ${stop.sequence} (opens in a new tab)`}
          data-testid="stop-photo"
        >
          <Camera aria-hidden className="size-3" />
          Photo
        </a>
      ) : null}
      {o.photoDeleted ? (
        <span
          className="inline-flex items-center gap-1 px-1 py-px text-muted-foreground"
          title="Deleted after the company's photo retention period"
          data-testid="stop-photo-deleted"
        >
          <CameraOff aria-hidden className="size-3" />
          Photo deleted
        </span>
      ) : null}
      {o.cash ? (
        <span
          className={cn(
            "inline-flex items-center gap-1 rounded px-1.5 py-px font-semibold",
            o.cash.differs ? "bg-status-delayed-bg text-status-delayed" : "text-muted-foreground",
          )}
          title={o.cash.title}
          data-testid="stop-cash"
        >
          <Banknote aria-hidden className="size-3" />
          {o.cash.label}
        </span>
      ) : null}
      {o.code ? (
        <span
          className={cn(
            "inline-flex items-center gap-1 rounded px-1.5 py-px font-semibold",
            o.code.kind === "verified"
              ? "text-status-on-time"
              : o.code.kind === "unverified"
                ? "bg-status-delayed-bg text-status-delayed"
                : "text-muted-foreground",
          )}
          title={o.code.title}
          data-testid="stop-code"
        >
          {o.code.kind === "verified" ? (
            <ShieldCheck aria-hidden className="size-3" />
          ) : o.code.kind === "unverified" ? (
            <ShieldAlert aria-hidden className="size-3" />
          ) : (
            <ShieldOff aria-hidden className="size-3" />
          )}
          {o.code.label}
        </span>
      ) : null}
      {o.syncedLate ? (
        <span
          className="inline-flex items-center gap-1 rounded bg-status-delayed-bg px-1.5 py-px font-semibold text-status-delayed"
          title="The driver's phone sent this over an hour after it happened"
          data-testid="stop-synced-late"
        >
          <Clock aria-hidden className="size-3" />
          Synced late
        </span>
      ) : null}
      {o.note ? (
        <span className="w-full break-words text-muted-foreground" data-testid="stop-note">
          “{o.note}”
        </span>
      ) : null}
    </div>
  );
}

/** The selected route's stops in delivery order; drag (or use the menu) to change them. */
export function StopsPanel({
  className,
  n,
  route,
  routes,
  editable,
  dropAt,
  onMove,
  onClose,
}: {
  className?: string;
  n: number;
  route: PlanRoute;
  routes: NumberedRoute[];
  editable: boolean;
  /** Where a stop dragged in from elsewhere would land (shows "Drop here"). */
  dropAt: number | null;
  onMove: (m: Move) => void;
  onClose: () => void;
}) {
  const { setNodeRef, isOver } = useDroppable({ id: stopsDropId(route.id), data: { routeId: route.id }, disabled: !editable });
  const problems = routeProblems(route);
  const items = route.stops.map((s) => stopDragId(s.orderId));
  return (
    <FloatingPanel
      className={cn("flex min-h-0 flex-col overflow-hidden", className)}
      data-map-avoid="right"
      aria-label={`Route R${n} stops`}
      data-testid="stops-panel"
    >
      <div className="border-b border-border px-4 pt-3.5 pb-3">
        <div className="flex items-start gap-2">
          <RouteChip n={n} className="mt-0.5" />
          <div className="min-w-0 flex-1">
            {/* Names wrap rather than truncate: the panel header has room for two lines. */}
            <h2 className="text-[15px] leading-6 font-semibold break-words">
              {route.driver?.name ?? "No driver"}
              <span className="ml-1.5 text-sm font-normal whitespace-nowrap text-muted-foreground">
                · {plural(route.stops.length, "stop")}
              </span>
              {route.locked ? (
                <span className="ml-1.5 inline-flex items-center gap-1 align-middle text-xs font-medium text-muted-foreground">
                  <Lock aria-hidden className="size-3" />
                  Edited
                </span>
              ) : null}
            </h2>
            <p className="text-xs break-words text-muted-foreground">
              {[route.vehicle.registrationNumber, route.vehicle.vehicleType].filter(Boolean).join(" · ")}
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="-mt-1 -mr-2 flex size-9 items-center justify-center rounded-lg text-muted-foreground hover:bg-muted"
            aria-label="Close route"
          >
            <X aria-hidden className="size-4" />
          </button>
        </div>
        <p className="mt-2 text-xs text-muted-foreground tabular-nums" data-testid="route-totals">
          {formatKm(route.plannedDistanceM)} · {formatDuration(route.plannedDurationS)}
          {route.plannedStartS !== null && route.plannedEndS !== null
            ? ` · ${clock(route.plannedStartS)}–${clock(route.plannedEndS)}`
            : ""}{" "}
          ·{" "}
          <span className={cn(route.overCapacity > 0 && "font-semibold text-status-failed")}>
            load {route.load} / {route.capacity}
          </span>
        </p>
        {problems.length ? (
          <p
            className="mt-1.5 flex items-start gap-1.5 rounded-md bg-status-failed-bg px-2 py-1 text-xs font-medium text-status-failed"
            data-testid="route-problems"
          >
            <TriangleAlert aria-hidden className="mt-px size-3.5 shrink-0" />
            {problems.join(" · ")}
          </p>
        ) : null}
        {route.pathSource === "straight" ? (
          <p className="mt-1 text-xs text-status-delayed">Approximate line: road data was unavailable.</p>
        ) : null}
      </div>
      <div className="flex items-center justify-between px-4 pt-3 pb-1">
        <h3 className="text-xs font-semibold tracking-wide text-muted-foreground uppercase">Order of delivery</h3>
        {editable && route.stops.length > 1 ? (
          <span className="flex items-center gap-1 text-xs font-medium text-brand">
            <ArrowUpDown aria-hidden className="size-3.5" />
            Drag to reorder
          </span>
        ) : null}
      </div>
      <SortableContext items={items} strategy={verticalListSortingStrategy}>
        <ol
          ref={setNodeRef}
          // The scrollbar gets its own gutter, so it never covers or pushes out the times.
          className={cn(
            "min-h-16 flex-1 space-y-1.5 overflow-x-hidden overflow-y-auto px-3 pb-3 [scrollbar-gutter:stable]",
            isOver && dropAt === null && "bg-brand-subtle/60",
          )}
          data-testid="stop-list"
          tabIndex={0}
          aria-label="Stops in delivery order"
        >
          {route.stops.map((s, i) => (
            <Fragment key={s.orderId}>
              {dropAt === i ? <DropHere /> : null}
              <StopCard
                stop={s}
                index={i}
                count={route.stops.length}
                n={n}
                routeId={route.id}
                routes={routes}
                editable={editable}
                onMove={onMove}
              />
            </Fragment>
          ))}
          {dropAt !== null && dropAt >= route.stops.length ? <DropHere /> : null}
          {!route.stops.length ? (
            <li className="px-1 py-4 text-center text-xs text-muted-foreground">
              No stops. {editable ? "Drag stops or unserved orders here." : ""}
            </li>
          ) : null}
        </ol>
      </SortableContext>
    </FloatingPanel>
  );
}

