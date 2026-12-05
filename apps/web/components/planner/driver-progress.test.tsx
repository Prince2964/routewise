// #71: a published plan shows what the drivers did: route progress, each stop's outcome, and
// Unpublish blocked once someone has started.
import { DndContext } from "@dnd-kit/core";
import type { PlanDetail, PlanRoute, RouteStop } from "@routewise/shared";
import { act, render, renderHook, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { TooltipProvider } from "@/components/ui/tooltip";
import { numberRoutes, pinStatus, routeProgress, stopOutcome, timeIST } from "@/lib/planner";

import { UNPUBLISH_STARTED, UnpublishButton } from "./plan-controls";
import { RouteList } from "./route-list";
import { StopsPanel } from "./stops-panel";
import { type EditorActions, type PlanEditor, usePlanEditor } from "./use-plan-editor";

vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh: vi.fn(), replace: vi.fn(), push: vi.fn() }) }));

function stop(i: number, over: Partial<RouteStop> = {}): RouteStop {
  return {
    id: `s-${i}`,
    sequence: i,
    orderId: `o-${i}`,
    externalRef: `DEMO-S${i}`,
    customerName: `Customer ${i}`,
    area: "Saket",
    location: { lat: 28.5 + i / 1000, lng: 77.2 },
    plannedArrivalS: 9 * 3600 + i * 600,
    plannedDepartureS: 9 * 3600 + i * 600 + 300,
    timeWindowStartS: null,
    timeWindowEndS: null,
    demand: 1,
    lateS: 0,
    lateness: null,
    status: "pending",
    arrivedAt: null,
    completedAt: null,
    failureReason: null,
    syncedLate: false,
    hasPhoto: false,
    codeStatus: null,
    photoDeleted: false,
    codAmountPaise: 0,
    codCollectedPaise: null,
    note: null,
    ...over,
  };
}

function route(id: string, over: Partial<PlanRoute> = {}): PlanRoute {
  return {
    id,
    vehicle: { id: `v-${id}`, registrationNumber: `DL-1DM-${id}`, vehicleType: "Tata Ace" },
    capacity: 40,
    driver: { id: `d-${id}`, name: `Driver ${id}` },
    path: null,
    pathSource: "osrm",
    plannedDistanceM: 18_000,
    plannedDurationS: 4 * 3600,
    plannedStartS: 9 * 3600,
    plannedEndS: 13 * 3600,
    load: 19,
    stops: Array.from({ length: 19 }, (_, i) => stop(i + 1)),
    shiftEndS: 19 * 3600,
    overCapacity: 0,
    overShiftS: 0,
    locked: false,
    status: "planned",
    startedAt: null,
    completedAt: null,
    done: 0,
    notAttempted: 0,
    ...over,
  };
}

function plan(routes: PlanRoute[], over: Partial<PlanDetail> = {}): PlanDetail {
  return {
    id: "p-1",
    date: "2026-11-22",
    status: "published",
    routesDetail: routes,
    unservedOrders: [],
    routes: routes.length,
    orders: 0,
    served: 0,
    unserved: 0,
    totalDistanceM: 0,
    totalDurationS: 0,
    warnings: [],
    savings: null,
    manualEditsDistanceM: 0,
    costPerKmPaise: 800,
    costPerVehicleDayPaise: 180000,
    version: 3,
    started: false,
    undo: { possible: false, message: null },
    ...over,
  } as unknown as PlanDetail;
}

// Suresh's route on 22 Nov: on the road, stops 1 and 2 failed.
const suresh = route("1002", {
  status: "in_progress",
  startedAt: "2026-11-22T03:30:00Z",
  completedAt: null,
  done: 2,
  stops: Array.from({ length: 19 }, (_, i) =>
    i === 0
      ? stop(1, { status: "failed", failureReason: "refused", completedAt: "2026-11-22T08:35:00Z" })
      : i === 1
        ? stop(2, { status: "failed", failureReason: "other", completedAt: "2026-11-22T09:10:00Z", syncedLate: true })
        : stop(i + 1),
  ),
});

describe("display maths", () => {
  it("route progress: Not started / On the road / Done, failed counted as done", () => {
    expect(routeProgress(route("a"))).toMatchObject({ state: "not_started", label: "Not started" });
    expect(routeProgress(suresh)).toMatchObject({ state: "on_the_road", label: "On the road", text: "2 of 19 done" });
    const finished = { ...suresh, done: 19 };
    expect(routeProgress(finished)).toMatchObject({ state: "done", label: "Done", text: "19 of 19 done" });
    expect(routeProgress({ ...route("b"), status: "completed", done: 3 }).label).toBe("Done");
  });

  it("an ended route counts the stops it never got to (#60)", () => {
    const ended = { ...suresh, status: "completed" as const, notAttempted: 17 };
    expect(routeProgress(ended)).toMatchObject({ state: "done", text: "2 of 19 done", notAttempted: "17 not attempted" });
    expect(routeProgress(suresh).notAttempted).toBeNull();
    expect(stopOutcome(stop(3, { status: "not_attempted" }))).toMatchObject({
      kind: "not_attempted",
      label: "Not attempted",
      reason: null,
      cash: null,
      code: null,
    });
  });

  it("stop outcome: label, reason, India time, synced late", () => {
    expect(stopOutcome(stop(5))).toBeNull();
    expect(stopOutcome(suresh.stops[0])).toEqual({
      kind: "failed",
      label: "Failed",
      reason: "Customer refused",
      time: "14:05",
      syncedLate: false,
      photoUrl: null,
      photoDeleted: false,
      code: null,
      cash: null,
      note: null,
    });
    expect(stopOutcome(suresh.stops[1])).toMatchObject({ reason: "Other reason", time: "14:40", syncedLate: true });
    expect(stopOutcome(stop(3, { status: "delivered", completedAt: "2026-11-22T06:00:00Z" }))).toMatchObject({
      label: "Delivered",
      reason: null,
      time: "11:30",
    });
    expect(stopOutcome(stop(4, { status: "delivered", completedAt: "2026-11-22T06:00:00Z", hasPhoto: true }))).toMatchObject({
      label: "Delivered",
      photoUrl: "/api/pod-photo/s-4",
    });
    const coded = (codeStatus: "verified" | "unverified" | "not_sent" | null) =>
      stopOutcome(stop(5, { status: "delivered", completedAt: "2026-11-22T06:00:00Z", codeStatus }))?.code;
    expect(coded("verified")).toEqual({ kind: "verified", label: "Code verified", title: expect.any(String) });
    expect(coded("unverified")).toMatchObject({ kind: "unverified", label: "Code not verified" });
    expect(coded("not_sent")).toMatchObject({ kind: "not_sent", label: "No code" });
    expect(coded(null)).toBeNull();

    const paid = (codAmountPaise: number, codCollectedPaise: number | null) =>
      stopOutcome(stop(7, { status: "delivered", completedAt: "2026-11-22T06:00:00Z", codAmountPaise, codCollectedPaise }))?.cash;
    expect(paid(49900, 49900)).toEqual({ label: "Cash ₹499", differs: false, title: "Collected ₹499, as due" });
    expect(paid(49900, 45000)).toEqual({ label: "Cash ₹450 of ₹499", differs: true, title: "Collected ₹450; ₹499 was due" });
    expect(paid(0, 10000)).toMatchObject({ label: "Cash ₹100 of ₹0", differs: true });
    expect(paid(0, null)).toBeNull();
    expect(paid(0, 0)).toBeNull();
    const gone = stopOutcome(stop(8, { status: "delivered", completedAt: "2026-11-22T06:00:00Z", photoDeleted: true }));
    expect(gone).toMatchObject({ photoUrl: null, photoDeleted: true });
    const noted = stopOutcome(stop(9, { status: "failed", failureReason: "other", note: "Gate locked", completedAt: "2026-11-22T06:00:00Z" }));
    expect(noted).toMatchObject({ reason: "Other reason", note: "Gate locked" });
    expect(stopOutcome(stop(6, { status: "failed", failureReason: "refused", completedAt: "2026-11-22T06:00:00Z" }))?.code).toBeNull();
    expect(timeIST("2026-11-21T18:45:00Z")).toBe("00:15");
  });

  it("map badges: failed wins, delivered only when all were", () => {
    expect(pinStatus(["pending"])).toBeNull();
    expect(pinStatus(["delivered"])).toBe("delivered");
    expect(pinStatus(["delivered", "failed", "pending"])).toBe("failed");
    expect(pinStatus(["delivered", "pending"])).toBeNull();
    expect(pinStatus([])).toBeNull();
  });
});

function renderList(p: PlanDetail) {
  return render(
    <DndContext>
      <TooltipProvider>
        <RouteList
          plan={p}
          routes={numberRoutes(p.routesDetail)}
          sort="number"
          onSort={() => {}}
          selectedId={null}
          onSelect={() => {}}
          ordersForDate={0}
          busy={false}
        />
      </TooltipProvider>
    </DndContext>,
  );
}

describe("route rows", () => {
  it("a published plan shows each route's status and progress", () => {
    renderList(plan([suresh, route("1003")]));
    const [r1, r2] = screen.getAllByTestId("route-progress");
    expect(r1).toHaveTextContent("On the road2 of 19 done");
    expect(r2).toHaveTextContent("Not started");
    expect(r2).not.toHaveTextContent("of 19");
  });

  it("a plan that isn't published shows no progress", () => {
    renderList(plan([route("1003")], { status: "ready" }));
    expect(screen.queryByTestId("route-progress")).toBeNull();
  });
});

describe("stop list", () => {
  it("shows Failed with the reason and time, and synced late", () => {
    render(
      <DndContext>
        <StopsPanel
          n={1}
          route={suresh}
          routes={numberRoutes([suresh])}
          editable={false}
          dropAt={null}
          onMove={() => {}}
          onClose={() => {}}
        />
      </DndContext>,
    );
    const outcomes = screen.getAllByTestId("stop-outcome");
    expect(outcomes).toHaveLength(2); // only the stops the driver recorded
    expect(outcomes[0]).toHaveTextContent("Failed· Customer refused· 14:05");
    expect(within(outcomes[0]).queryByTestId("stop-synced-late")).toBeNull();
    expect(outcomes[1]).toHaveTextContent("Failed· Other reason· 14:40");
    expect(within(outcomes[1]).getByTestId("stop-synced-late")).toHaveTextContent("Synced late");
  });
});

describe("Unpublish", () => {
  const editor = (p: PlanDetail) => ({ plan: p, busy: false, unpublish: vi.fn() }) as unknown as PlanEditor;

  it("is disabled once a driver has started, and says why", async () => {
    render(
      <TooltipProvider>
        <UnpublishButton editor={editor(plan([suresh], { started: true }))} />
      </TooltipProvider>,
    );
    expect(screen.getByRole("button", { name: "Unpublish" })).toBeDisabled();
    await userEvent.hover(screen.getByTestId("unpublish-blocked"));
    expect(await screen.findAllByText(UNPUBLISH_STARTED)).not.toHaveLength(0);
    expect(UNPUBLISH_STARTED).toBe("A driver has already started. You can't unpublish.");
  });

  it("works before anyone starts", () => {
    render(
      <TooltipProvider>
        <UnpublishButton editor={editor(plan([route("1003")]))} />
      </TooltipProvider>,
    );
    expect(screen.getByRole("button", { name: "Unpublish" })).toBeEnabled();
    expect(screen.queryByTestId("unpublish-blocked")).toBeNull();
  });
});

describe("the editor shows fresh driver progress", () => {
  it("prefers the server's plan at the same version (progress doesn't bump it)", async () => {
    const before = plan([route("1002")], { version: 3 });
    const actions = {
      setRouteDriver: vi.fn(async () => ({ ok: true as const, data: before })),
    } as unknown as EditorActions;
    const { result, rerender } = renderHook(({ p }) => usePlanEditor(p, actions), { initialProps: { p: before } });
    await act(async () => {
      await result.current.setDriver("1002", "d-x"); // the editor now holds its own copy, v3
    });
    const refreshed = plan([suresh], { version: 3, started: true }); // the 60 s refresh
    rerender({ p: refreshed });
    expect(result.current.plan?.routesDetail[0].status).toBe("in_progress");
    expect(result.current.plan?.started).toBe(true);
  });

  it("a delivery shows the cash against what was due, an old one that its photo was deleted", () => {
    const r = {
      ...suresh,
      stops: suresh.stops.map((x, i) =>
        i === 0
          ? { ...x, status: "delivered" as const, completedAt: "2026-11-22T09:30:00Z", codAmountPaise: 49900, codCollectedPaise: 45000 }
          : i === 1
            ? { ...x, status: "delivered" as const, completedAt: "2026-11-22T09:40:00Z", photoDeleted: true }
            : x,
      ),
    };
    render(
      <DndContext>
        <StopsPanel n={1} route={r} routes={numberRoutes([r])} editable={false} dropAt={null} onMove={() => {}} onClose={() => {}} />
      </DndContext>,
    );
    const [first, second] = screen.getAllByTestId("stop-outcome");
    const cash = within(first).getByTestId("stop-cash");
    expect(cash).toHaveTextContent("Cash ₹450 of ₹499");
    expect(cash).toHaveAttribute("title", "Collected ₹450; ₹499 was due");
    expect(within(second).queryByTestId("stop-photo")).toBeNull();
    expect(within(second).getByTestId("stop-photo-deleted")).toHaveTextContent("Photo deleted");
  });

  it("a failed delivery shows the driver's note", () => {
    const r = {
      ...suresh,
      stops: suresh.stops.map((x, i) => (i === 1 ? { ...x, note: "Gate locked, guard absent" } : x)),
    };
    render(
      <DndContext>
        <StopsPanel n={1} route={r} routes={numberRoutes([r])} editable={false} dropAt={null} onMove={() => {}} onClose={() => {}} />
      </DndContext>,
    );
    expect(within(screen.getAllByTestId("stop-outcome")[1]).getByTestId("stop-note")).toHaveTextContent("“Gate locked, guard absent”");
  });

  it("a delivery says whether the customer's code was verified", () => {
    const r = {
      ...suresh,
      stops: suresh.stops.map((x, i) =>
        i === 0
          ? { ...x, status: "delivered" as const, completedAt: "2026-11-22T09:30:00Z", codeStatus: "verified" as const }
          : i === 1
            ? { ...x, status: "delivered" as const, completedAt: "2026-11-22T09:40:00Z", codeStatus: "unverified" as const }
            : x,
      ),
    };
    render(
      <DndContext>
        <StopsPanel n={1} route={r} routes={numberRoutes([r])} editable={false} dropAt={null} onMove={() => {}} onClose={() => {}} />
      </DndContext>,
    );
    const [first, second] = screen.getAllByTestId("stop-outcome");
    expect(within(first).getByTestId("stop-code")).toHaveTextContent("Code verified");
    const flag = within(second).getByTestId("stop-code");
    expect(flag).toHaveTextContent("Code not verified");
    expect(flag).toHaveAttribute("title", expect.stringMatching(/customer's code/));
  });

  it("a delivery shows ✓ Delivered and a link to its photo", () => {
    const r = {
      ...suresh,
      stops: suresh.stops.map((x, i) =>
        i === 2 ? { ...x, status: "delivered" as const, completedAt: "2026-11-22T09:30:00Z", hasPhoto: true } : x,
      ),
    };
    render(
      <DndContext>
        <StopsPanel n={1} route={r} routes={numberRoutes([r])} editable={false} dropAt={null} onMove={() => {}} onClose={() => {}} />
      </DndContext>,
    );
    const delivered = screen.getAllByTestId("stop-outcome")[2];
    expect(delivered).toHaveTextContent(/^Delivered· 15:00/);
    const link = within(delivered).getByRole("link", { name: "Delivery photo, stop 3 (opens in a new tab)" });
    expect(link).toHaveAttribute("href", "/api/pod-photo/s-3");
    expect(link).toHaveAttribute("target", "_blank");
    expect(within(screen.getAllByTestId("stop-outcome")[0]).queryByTestId("stop-photo")).toBeNull();
  });
});
