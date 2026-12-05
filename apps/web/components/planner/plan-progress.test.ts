// #17: a published plan polls only the drivers' progress and lays it over the plan on screen.
import type { PlanDetail, PlanProgress, PlanRoute, RouteStop, StopProgress } from "@routewise/shared";
import { describe, expect, it, vi } from "vitest";

import { withProgress } from "@/lib/planner";

import { pollProgress } from "./plan-progress";

const stop = (id: string) =>
  ({
    id,
    externalRef: `R-${id}`,
    customerName: `Customer ${id}`,
    status: "pending",
    arrivedAt: null,
    completedAt: null,
    failureReason: null,
    syncedLate: false,
    hasPhoto: false,
    codeStatus: null,
    photoDeleted: false,
    codAmountPaise: 5000,
    codCollectedPaise: null,
    note: null,
  }) as unknown as RouteStop;

const route = (id: string, stops: string[]) =>
  ({
    id,
    status: "planned",
    startedAt: null,
    completedAt: null,
    done: 0,
    notAttempted: 0,
    plannedDistanceM: 1000,
    stops: stops.map(stop),
  }) as unknown as PlanRoute;

const PLAN = {
  id: "p-1",
  version: 4,
  status: "published",
  started: false,
  routesDetail: [route("r-1", ["a", "b"]), route("r-2", ["c"])],
} as unknown as PlanDetail;

const delivered: StopProgress = {
  id: "a",
  status: "delivered",
  arrivedAt: null,
  completedAt: "2026-11-25T05:00:00Z",
  failureReason: null,
  syncedLate: false,
  hasPhoto: true,
  codeStatus: "verified",
  photoDeleted: false,
  codCollectedPaise: 5000,
  note: null,
};

const PROGRESS: PlanProgress = {
  planId: "p-1",
  version: 4,
  status: "published",
  started: true,
  routes: [
    {
      id: "r-1",
      status: "in_progress",
      startedAt: "2026-11-25T04:30:00Z",
      completedAt: null,
      done: 1,
      notAttempted: 0,
      stops: [delivered],
    },
  ],
};

describe("withProgress", () => {
  it("lays the drivers' progress over the plan and keeps everything else", () => {
    const out = withProgress(PLAN, PROGRESS)!;
    expect(out.started).toBe(true);
    const [r1, r2] = out.routesDetail;
    expect(r1).toMatchObject({
      status: "in_progress",
      startedAt: "2026-11-25T04:30:00Z",
      completedAt: null,
      done: 1,
      plannedDistanceM: 1000,
    });
    expect(r1.stops[0]).toMatchObject({
      status: "delivered",
      hasPhoto: true,
      customerName: "Customer a",
      codAmountPaise: 5000,
    });
    expect(r1.stops[1]).toBe(PLAN.routesDetail[0].stops[1]);
    expect(r2).toBe(PLAN.routesDetail[1]);
  });

  it("ignores progress for another plan or version, or none at all", () => {
    expect(withProgress(PLAN, { ...PROGRESS, version: 5 })).toBe(PLAN);
    expect(withProgress(PLAN, { ...PROGRESS, planId: "p-2" })).toBe(PLAN);
    expect(withProgress(PLAN, null)).toBe(PLAN);
    expect(withProgress(null, PROGRESS)).toBeNull();
  });
});

function answering(status: number, body?: unknown) {
  return vi.fn(async () => new Response(body === undefined ? null : JSON.stringify(body), { status }));
}

describe("pollProgress", () => {
  it("asks our route handler, lets the browser revalidate with the ETag, and applies the answer", async () => {
    const reload = vi.fn();
    const apply = vi.fn();
    const fetchMock = answering(200, PROGRESS);
    await pollProgress(PLAN, reload, apply, fetchMock);
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/plans/p-1/progress",
      expect.objectContaining({ cache: "no-cache" }),
    );
    expect(apply).toHaveBeenCalledWith(PROGRESS);
    expect(reload).not.toHaveBeenCalled();
  });

  it("the plan itself changed (version or status): reloads the page instead", async () => {
    for (const changed of [{ version: 5 }, { status: "ready" }]) {
      const reload = vi.fn();
      const apply = vi.fn();
      await pollProgress(PLAN, reload, apply, answering(200, { ...PROGRESS, ...changed }));
      expect(reload).toHaveBeenCalledOnce();
      expect(apply).not.toHaveBeenCalled();
    }
  });

  it("session expired: reloads (which renews it)", async () => {
    const reload = vi.fn();
    await pollProgress(PLAN, reload, vi.fn(), answering(401, { error: {} }));
    expect(reload).toHaveBeenCalledOnce();
  });

  it("offline, 5xx, 304, junk or another plan: keeps what's shown", async () => {
    const reload = vi.fn();
    const apply = vi.fn();
    const offline = vi.fn(async (): Promise<Response> => {
      throw new TypeError("Failed to fetch");
    });
    await pollProgress(PLAN, reload, apply, offline);
    await pollProgress(PLAN, reload, apply, answering(503, { error: {} }));
    await pollProgress(PLAN, reload, apply, answering(304));
    await pollProgress(PLAN, reload, apply, vi.fn(async () => new Response("<html>", { status: 200 })));
    await pollProgress(PLAN, reload, apply, answering(200, { ...PROGRESS, planId: "p-2" }));
    expect(reload).not.toHaveBeenCalled();
    expect(apply).not.toHaveBeenCalled();
  });

  it("no plan: nothing to ask", async () => {
    const fetchMock = answering(200, PROGRESS);
    await pollProgress(null, vi.fn(), vi.fn(), fetchMock);
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
