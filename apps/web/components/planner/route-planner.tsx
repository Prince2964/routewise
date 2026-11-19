"use client";

import type { LatLng, PlanDetail } from "@routewise/shared";
import { useSearchParams } from "next/navigation";
import { useCallback, useMemo, useState, useSyncExternalStore } from "react";

import { PlannerHeader } from "@/components/planner/planner-header";
import { PlannerMap } from "@/components/planner/planner-map";
import { RouteList } from "@/components/planner/route-list";
import { StopsPanel } from "@/components/planner/stops-panel";
import { Timeline } from "@/components/planner/timeline";
import { type PlannerActions, useOptimize } from "@/components/planner/use-optimize";
import { numberRoutes, type RouteSort } from "@/lib/planner";
import { cn } from "@/lib/utils";

const WIDE = "(min-width: 768px)";

/** Below 768px the planner is the route list only (no map or timeline). */
function useWide(): boolean {
  return useSyncExternalStore(
    (cb) => {
      const mq = window.matchMedia(WIDE);
      mq.addEventListener("change", cb);
      return () => mq.removeEventListener("change", cb);
    },
    () => window.matchMedia(WIDE).matches,
    () => true,
  );
}

export function RoutePlanner({
  date,
  today,
  depot,
  plan,
  ordersForDate,
  actions,
}: {
  date: string;
  today: string;
  depot: { id: string; name: string; location: LatLng };
  plan: PlanDetail | null;
  ordersForDate: number;
  actions: PlannerActions;
}) {
  const params = useSearchParams();
  const wide = useWide();
  const [sort, setSort] = useState<RouteSort>("number");
  const optimize = useOptimize({ plan, date, depotId: depot.id, actions });

  const routes = useMemo(() => numberRoutes(plan?.routesDetail ?? []), [plan]);
  const wanted = params.get("route");
  const selected = routes.find((r) => r.route.id === wanted) ?? null;

  // The selection lives in the URL (?route=) without refetching the page.
  const select = useCallback(
    (routeId: string | null) => {
      const p = new URLSearchParams(window.location.search);
      if (routeId && routeId !== wanted) p.set("route", routeId);
      else p.delete("route");
      const qs = p.toString();
      window.history.replaceState(null, "", qs ? `?${qs}` : window.location.pathname);
    },
    [wanted],
  );

  const depotLocation = plan?.depotLocation ?? depot.location;
  const hasRoutes = routes.length > 0;

  return (
    <>
      {wide ? (
        <div className="fixed inset-0">
          <PlannerMap
            routes={routes}
            selectedId={selected?.route.id ?? null}
            depot={{ name: depot.name, location: depotLocation }}
            unserved={plan?.unservedOrders ?? []}
            onSelect={select}
          />
        </div>
      ) : null}

      <div className="pointer-events-none relative flex h-full flex-col gap-4">
        <PlannerHeader
          date={date}
          depotName={depot.name}
          plan={plan}
          ordersForDate={ordersForDate}
          optimize={optimize}
        />

        <div
          className={cn(
            "grid min-h-0 flex-1 gap-4",
            "md:grid-cols-[300px_minmax(0,1fr)] md:grid-rows-[minmax(0,1fr)_auto]",
            "xl:grid-cols-[340px_minmax(0,1fr)_320px]",
          )}
        >
          <RouteList
            className="pointer-events-auto md:row-span-2"
            plan={plan}
            routes={routes}
            sort={sort}
            onSort={setSort}
            selectedId={selected?.route.id ?? null}
            onSelect={select}
            ordersForDate={ordersForDate}
            busy={!!optimize.job}
          />

          {wide && selected ? (
            <StopsPanel
              className={cn(
                "pointer-events-auto",
                // Beside the map at 1366; over its right side at 1024.
                "md:col-start-2 md:row-start-1 md:w-[300px] md:justify-self-end",
                "xl:col-start-3 xl:row-span-2 xl:w-auto xl:justify-self-stretch",
              )}
              n={selected.n}
              route={selected.route}
              onClose={() => select(null)}
            />
          ) : null}

          {wide && hasRoutes ? (
            <Timeline
              className="pointer-events-auto self-end md:col-start-2 md:row-start-2"
              routes={routes}
              selectedId={selected?.route.id ?? null}
              onSelect={select}
              date={date}
              isToday={date === today}
            />
          ) : null}
        </div>
      </div>
    </>
  );
}
