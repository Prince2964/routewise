// #20: in the public demo, the plans the simulator drives are view only for visitors (a note
// links to the practice plan); the practice plan says what it is and can be changed.
import { DndContext } from "@dnd-kit/core";
import type { PlanDetail, PlanRoute } from "@routewise/shared";
import { render, renderHook, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { TooltipProvider } from "@/components/ui/tooltip";
import { numberRoutes } from "@/lib/planner";

import { PRACTICE_NOTE, practicePlanHref } from "./demo-plan-note";
import { PlannerHeader } from "./planner-header";
import { RouteList } from "./route-list";
import type { useOptimize } from "./use-optimize";
import { type EditorActions, type PlanEditor, usePlanEditor } from "./use-plan-editor";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ refresh: vi.fn(), replace: vi.fn(), push: vi.fn() }),
  usePathname: () => "/route-planner",
  useSearchParams: () => new URLSearchParams(),
}));

const ROUTE = {
  id: "r-1",
  vehicle: { id: "v-1", registrationNumber: "DL-1DM-1001", vehicleType: "Tata Ace" },
  capacity: 40,
  driver: { id: "d-1", name: "Ravi Kumar" },
  path: null,
  stops: [],
  locked: false,
  status: "planned",
  done: 0,
  notAttempted: 0,
} as unknown as PlanRoute;

function plan(over: Partial<PlanDetail>): PlanDetail {
  return {
    id: "p-live",
    date: "2026-12-08",
    status: "published",
    routesDetail: [ROUTE],
    unservedOrders: [],
    warnings: [],
    savings: null,
    optimizedAt: "2026-12-08T00:00:00Z",
    version: 4,
    started: false,
    undo: { possible: true, message: null },
    lastChange: null,
    demoKind: "live",
    viewOnly: true,
    ...over,
  } as unknown as PlanDetail;
}

const optimize = {
  job: null,
  starting: false,
  error: null,
  finished: null,
  start: vi.fn(),
  dismiss: vi.fn(),
} as unknown as ReturnType<typeof useOptimize>;

function header(p: PlanDetail, practiceHref: string | null = null) {
  const editor = { plan: p, busy: false, editable: p.status === "ready" && !p.viewOnly, conflict: null };
  return render(
    <TooltipProvider>
      <PlannerHeader
        date="2026-12-08"
        depotName="Okhla Hub"
        plan={p}
        ordersForDate={160}
        optimize={optimize}
        editor={editor as unknown as PlanEditor}
        practiceHref={practiceHref}
      />
    </TooltipProvider>,
  );
}

describe("a live demo plan, for a visitor", () => {
  it("has no Unpublish and says it is view only, with a link to the practice plan", () => {
    const href = practicePlanHref("2026-12-08", "p-practice");
    header(plan({}), href);
    expect(screen.queryByRole("button", { name: "Unpublish" })).toBeNull();
    const note = screen.getByTestId("demo-view-only");
    expect(note).toHaveTextContent("Live demo plan, view only. Try editing in the practice plan →");
    expect(screen.getByRole("link", { name: "Try editing in the practice plan →" })).toHaveAttribute(
      "href",
      "/route-planner?date=2026-12-08&plan=p-practice",
    );
  });

  it("unpublished (ready): no Optimize, Publish or Undo either", () => {
    header(plan({ status: "ready" }));
    for (const name of [/optimize/i, /publish to drivers/i, /undo/i]) {
      expect(screen.queryByRole("button", { name })).toBeNull();
    }
    expect(screen.getByTestId("demo-view-only")).toHaveTextContent("Try editing in the practice plan.");
  });

  it("can't be edited: no dragging, no driver menu", () => {
    const p = plan({ status: "ready" });
    const { result } = renderHook(() => usePlanEditor(p, {} as EditorActions));
    expect(result.current.editable).toBe(false);
    render(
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
            editable={result.current.editable}
            drivers={[{ id: "d-2", name: "Suresh Yadav" }]}
          />
        </TooltipProvider>
      </DndContext>,
    );
    expect(screen.queryByTestId("driver-menu-1")).toBeNull();
  });
});

describe("the practice plan", () => {
  it("can be optimized and edited, and says it never reaches drivers", () => {
    const p = plan({ id: "p-practice", demoKind: "practice", viewOnly: false, status: "ready" });
    const { result } = renderHook(() => usePlanEditor(p, {} as EditorActions));
    expect(result.current.editable).toBe(true);
    header(p);
    expect(screen.getByRole("button", { name: /re-optimize/i })).toBeEnabled();
    expect(screen.getByRole("button", { name: /publish to drivers/i })).toBeEnabled();
    expect(screen.getByTestId("demo-practice")).toHaveTextContent(PRACTICE_NOTE);
    expect(screen.queryByTestId("demo-view-only")).toBeNull();
  });

  it("an ordinary plan shows neither note", () => {
    header(plan({ demoKind: null, viewOnly: false }));
    expect(screen.queryByTestId("demo-practice")).toBeNull();
    expect(screen.queryByTestId("demo-view-only")).toBeNull();
    expect(screen.getByRole("button", { name: "Unpublish" })).toBeEnabled();
  });
});
