import { DndContext } from "@dnd-kit/core";
import type { PlanDetail, PlanRoute } from "@routewise/shared";
import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { numberRoutes } from "@/lib/planner";

import { RouteList } from "./route-list";

function route(id: string, distanceM: number, registrationNumber: string): PlanRoute {
  return {
    id,
    vehicle: { id: `v-${id}`, registrationNumber, vehicleType: "Tata Ace" },
    capacity: 40,
    driver: { id: `d-${id}`, name: "Venkataraghavan Subramaniam Iyer" },
    path: null,
    pathSource: "osrm",
    plannedDistanceM: distanceM,
    plannedDurationS: 9 * 3600,
    plannedStartS: 8 * 3600,
    plannedEndS: 17 * 3600,
    load: 38,
    stops: [],
    shiftEndS: 19 * 3600,
    overCapacity: 0,
    overShiftS: 0,
    locked: false,
    status: "planned",
    startedAt: null,
    completedAt: null,
    done: 0,
    notAttempted: 0,
  };
}

function planWith(routes: PlanRoute[]): PlanDetail {
  return {
    id: "p-1",
    date: "2030-01-15",
    status: "ready",
    routesDetail: routes,
    unservedOrders: [],
    routes: routes.length,
    orders: 0,
    served: 0,
    unserved: 0,
    totalDistanceM: routes.reduce((n, r) => n + r.plannedDistanceM, 0),
    totalDurationS: 0,
    warnings: [],
    savings: null,
    manualEditsDistanceM: 0,
    costPerKmPaise: 800,
    costPerVehicleDayPaise: 180000,
  } as unknown as PlanDetail;
}

describe("RouteList km (#14: never '116 k...')", () => {
  it("shows a 3-digit km value in full, outside the part that truncates", () => {
    // A long registration and driver name take the room first; they must give way, not the km.
    const routes = [
      route("r-1", 116_400, "HR-55AB-1234-LONG-REGISTRATION-NUMBER"),
      route("r-2", 1_204_000, "DL-1LC-4501"),
    ];
    const plan = planWith(routes);
    render(
      <DndContext>
        <RouteList
          plan={plan}
          routes={numberRoutes(routes)}
          sort="number"
          onSort={() => {}}
          selectedId={null}
          onSelect={() => {}}
          ordersForDate={0}
          busy={false}
        />
      </DndContext>,
    );

    const rows = [screen.getByTestId("route-row-1"), screen.getByTestId("route-row-2")];
    const expected = ["116 km", "1,204 km"];
    rows.forEach((row, i) => {
      const km = within(row).getByTestId("route-stops-km");
      expect(km).toHaveTextContent(`0 stops · ${expected[i]}`);
      // Nothing between the km and the row may clip it.
      for (let el: HTMLElement | null = km; el && el !== row; el = el.parentElement) {
        expect(el.className).not.toMatch(/\btruncate\b|\boverflow-hidden\b|\btext-ellipsis\b/);
      }
      expect(km.className).toMatch(/\bshrink-0\b/);
      expect(km.className).toMatch(/\bwhitespace-nowrap\b/);
    });
    // The registration is the part that truncates.
    expect(screen.getByText("HR-55AB-1234-LONG-REGISTRATION-NUMBER").className).toMatch(/\btruncate\b/);
  });
});

describe("RouteList driver progress (#60)", () => {
  it("shows how many stops an ended route never got to", () => {
    const ended: PlanRoute = {
      ...route("r-1", 20_000, "DL-1LC-4501"),
      status: "completed",
      done: 1,
      notAttempted: 2,
      stops: [{}, {}, {}] as PlanRoute["stops"],
    };
    const routes = [ended, route("r-2", 10_000, "DL-1LC-4502")];
    render(
      <DndContext>
        <RouteList
          plan={{ ...planWith(routes), status: "published" } as PlanDetail}
          routes={numberRoutes(routes)}
          sort="number"
          onSort={() => {}}
          selectedId={null}
          onSelect={() => {}}
          ordersForDate={0}
          busy={false}
        />
      </DndContext>,
    );
    const link = within(screen.getByTestId("route-item-1")).getByTestId("route-not-attempted");
    expect(link).toHaveTextContent("2 not attempted · Replan");
    // #80: to those orders on the Orders page.
    expect(link).toHaveAttribute("href", "/orders?tab=needs_replanning&fromRoute=r-1");
    expect(within(screen.getByTestId("route-item-2")).queryByTestId("route-not-attempted")).toBeNull();
  });
});
