"use client";

import {
  closestCenter,
  type CollisionDetection,
  DndContext,
  type DragEndEvent,
  type DragOverEvent,
  DragOverlay,
  type DragStartEvent,
  KeyboardSensor,
  PointerSensor,
  pointerWithin,
  useSensor,
  useSensors,
} from "@dnd-kit/core";
import { sortableKeyboardCoordinates } from "@dnd-kit/sortable";
import type { DriverRef, LatLng, PlanDetail, PlanProgress } from "@routewise/shared";
import { GripVertical } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useMemo, useState, useSyncExternalStore } from "react";

import { PlannerHeader } from "@/components/planner/planner-header";
import { PlannerMap } from "@/components/planner/planner-map";
import { RouteList, UNSERVED_DROP } from "@/components/planner/route-list";
import { StopsPanel } from "@/components/planner/stops-panel";
import { Timeline } from "@/components/planner/timeline";
import { type PlannerActions, useOptimize } from "@/components/planner/use-optimize";
import { type EditorActions, usePlanEditor } from "@/components/planner/use-plan-editor";
import { pollProgress } from "@/components/planner/plan-progress";
import { useProgressRefresh } from "@/components/planner/use-progress-refresh";
import { numberRoutes, type RouteSort, withProgress } from "@/lib/planner";
import { findOrder, type Move } from "@/lib/planner-edits";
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

type DragData = { orderId: string; routeId: string | null; index?: number };

/** Where a drop lands: a stop (before it), a stop list or route row (at the end), unserved. */
function target(plan: PlanDetail, overId: string, over: DragData | undefined): Move["toRouteId"] | undefined {
  if (overId === UNSERVED_DROP) return null;
  return over?.routeId ?? plan.routesDetail.find((r) => overId.endsWith(r.id))?.id;
}

// The pointer decides (a route row under the cursor wins); keyboard drags use the nearest.
const collision: CollisionDetection = (args) => {
  const hits = pointerWithin(args);
  return hits.length ? hits : closestCenter(args);
};

export function RoutePlanner({
  date,
  today,
  depot,
  plan: serverPlan,
  ordersForDate,
  drivers = [],
  actions,
  practiceHref = null,
}: {
  date: string;
  today: string;
  depot: { id: string; name: string; location: LatLng };
  plan: PlanDetail | null;
  ordersForDate: number;
  drivers?: DriverRef[];
  actions: PlannerActions & EditorActions;
  /** The public demo (#20): the practice plan, linked from a live plan's view-only note. */
  practiceHref?: string | null;
}) {
  const params = useSearchParams();
  const router = useRouter();
  const wide = useWide();
  const [sort, setSort] = useState<RouteSort>("number");
  const editor = usePlanEditor(serverPlan, actions);
  // A published plan: drivers are out; show their progress (#71). Every 60 s while the tab is
  // open, ask only for the progress (#17, an empty 304 when nothing changed) and lay it over the
  // plan; a changed plan (another version or status) reloads the page instead.
  const [progress, setProgress] = useState<PlanProgress | null>(null);
  useProgressRefresh(editor.plan?.status === "published", () => {
    void pollProgress(editor.plan, router.refresh, setProgress);
  });
  const plan = useMemo(() => withProgress(editor.plan, progress), [editor.plan, progress]);
  // The header's controls (Unpublish is blocked once a route started) see the progress too.
  const shown = { ...editor, plan };
  const optimize = useOptimize({ plan: serverPlan, date, depotId: depot.id, actions });

  const routes = useMemo(() => numberRoutes(plan?.routesDetail ?? []), [plan]);
  const wanted = params.get("route");
  const selected = routes.find((r) => r.route.id === wanted) ?? null;
  const editable = editor.editable && !optimize.job && !editor.busy;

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

  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 6 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  );
  const [dragging, setDragging] = useState<DragData | null>(null);
  const [dropAt, setDropAt] = useState<number | null>(null);

  function onDragStart(e: DragStartEvent) {
    setDragging((e.active.data.current as DragData) ?? null);
  }

  function onDragOver(e: DragOverEvent) {
    // "Drop here" for stops coming from another route or from unserved; same-route stops
    // make room by moving instead.
    const data = e.active.data.current as DragData | undefined;
    const over = e.over?.data.current as DragData | undefined;
    if (!selected || !data || !e.over || data.routeId === selected.route.id) return setDropAt(null);
    if (over?.routeId === selected.route.id) {
      setDropAt(over.index ?? selected.route.stops.length);
    } else setDropAt(null);
  }

  function onDragEnd(e: DragEndEvent) {
    setDragging(null);
    setDropAt(null);
    const data = e.active.data.current as DragData | undefined;
    if (!plan || !data || !e.over) return;
    const over = e.over.data.current as DragData | undefined;
    const toRouteId = target(plan, String(e.over.id), over);
    if (toRouteId === undefined) return;
    const len = plan.routesDetail.find((r) => r.id === toRouteId)?.stops.length ?? 0;
    // Onto a stop: take its place; onto a list or a route row: the end.
    const toIndex = over?.index ?? len;
    void editor.move({ orderId: data.orderId, toRouteId, toIndex });
  }

  const depotLocation = plan?.depotLocation ?? depot.location;
  const hasRoutes = routes.length > 0;
  const draggedName = (() => {
    if (!dragging || !plan) return null;
    const place = findOrder(plan, dragging.orderId);
    if (!place) return null;
    return place.kind === "route"
      ? (place.stop.customerName ?? place.stop.externalRef)
      : (place.order.customerName ?? place.order.externalRef);
  })();

  return (
    <DndContext
      sensors={sensors}
      collisionDetection={collision}
      onDragStart={onDragStart}
      onDragOver={onDragOver}
      onDragEnd={onDragEnd}
      onDragCancel={() => (setDragging(null), setDropAt(null))}
      accessibility={{
        screenReaderInstructions: {
          draggable:
            "To pick up a stop, press space or enter. Use the arrow keys to move it, space or enter to drop it, " +
            "or escape to cancel. The stop's menu can also move it to another route or take it off.",
        },
      }}
    >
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
          editor={shown}
          practiceHref={practiceHref}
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
            editable={editable}
            drivers={drivers}
            onMove={(m) => void editor.move(m)}
            onDriver={(routeId, driverId) => void editor.setDriver(routeId, driverId)}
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
              routes={routes}
              editable={editable}
              dropAt={dropAt}
              onMove={(m) => void editor.move(m)}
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

      <DragOverlay dropAnimation={null}>
        {draggedName ? (
          <div className="flex items-center gap-1.5 rounded-lg bg-background px-3 py-2 text-sm font-semibold shadow-panel ring-2 ring-brand">
            <GripVertical aria-hidden className="size-4 text-muted-foreground" />
            {draggedName}
          </div>
        ) : null}
      </DragOverlay>
    </DndContext>
  );
}
