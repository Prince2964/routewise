"use client";

import type { PlanRoute } from "@routewise/shared";
import { routeStyle } from "@routewise/shared";
import { X } from "lucide-react";

import { FloatingPanel } from "@/components/rw/floating-panel";
import { RouteChip } from "@/components/rw/route-chip";
import { clock, plural, timeWindow } from "@/lib/format";
import { formatDuration, formatKm } from "@/lib/planner";
import { cn } from "@/lib/utils";

/** The selected route's stops in delivery order (read-only; reordering is #14). */
export function StopsPanel({
  className,
  n,
  route,
  onClose,
}: {
  className?: string;
  n: number;
  route: PlanRoute;
  onClose: () => void;
}) {
  const { color, onColor } = routeStyle(n);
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
            <h2 className="truncate text-[15px] leading-6 font-semibold">
              {route.driver?.name ?? "No driver"}
              <span className="ml-1.5 text-sm font-normal text-muted-foreground">
                · {plural(route.stops.length, "stop")}
              </span>
            </h2>
            <p className="truncate text-xs text-muted-foreground">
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
        <p className="mt-2 text-xs text-muted-foreground tabular-nums">
          {formatKm(route.plannedDistanceM)} · {formatDuration(route.plannedDurationS)}
          {route.plannedStartS !== null && route.plannedEndS !== null
            ? ` · ${clock(route.plannedStartS)}–${clock(route.plannedEndS)}`
            : ""}{" "}
          · load {route.load} / {route.capacity}
        </p>
        {route.pathSource === "straight" ? (
          <p className="mt-1 text-xs text-status-delayed">Approximate line: road data was unavailable.</p>
        ) : null}
      </div>
      <h3 className="px-4 pt-3 pb-1 text-xs font-semibold tracking-wide text-muted-foreground uppercase">
        Order of delivery
      </h3>
      <ol
        className="min-h-0 flex-1 space-y-1.5 overflow-y-auto px-3 pb-3"
        data-testid="stop-list"
        tabIndex={0}
        aria-label="Stops in delivery order"
      >
        {route.stops.map((s) => (
          <li key={s.id} className="rounded-lg bg-background/70 px-3 py-2">
            <div className="flex items-start gap-2">
              <span
                className="flex size-5 shrink-0 items-center justify-center rounded-full text-[11px] font-bold tabular-nums"
                style={{ backgroundColor: color, color: onColor }}
              >
                {s.sequence}
              </span>
              <span className="min-w-0 flex-1">
                <span className="block truncate text-sm font-semibold">{s.customerName ?? s.externalRef}</span>
                <span className="block truncate text-xs text-muted-foreground">
                  {s.externalRef}
                  {s.area ? ` · ${s.area}` : ""}
                </span>
              </span>
              {s.plannedArrivalS !== null ? (
                <span className="text-xs font-semibold text-brand tabular-nums">
                  <span className="sr-only">Arrives </span>
                  {clock(s.plannedArrivalS)}
                </span>
              ) : null}
            </div>
            <div className="mt-1 flex gap-2 pl-7 text-[11px] tabular-nums">
              <span className="rounded bg-muted px-1.5 py-px text-muted-foreground">
                {timeWindow(s.timeWindowStartS, s.timeWindowEndS)}
              </span>
              <span className="text-muted-foreground">{plural(s.demand, "unit")}</span>
            </div>
          </li>
        ))}
      </ol>
    </FloatingPanel>
  );
}
