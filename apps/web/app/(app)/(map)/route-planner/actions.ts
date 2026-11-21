"use server";

import type { Job, OptimizeInput, PlanDetail, PlanEditInput } from "@routewise/shared";
import { revalidatePath } from "next/cache";

import type { ActionResult } from "@/lib/action-result";
import { callApi, callApiGet } from "@/lib/server-action";

function check(id: string): void {
  if (!/^[0-9a-f-]{36}$/i.test(id)) throw new Error("bad id");
}

function checkVersion(version: number): void {
  if (!Number.isInteger(version) || version < 1) throw new Error("bad version");
}

/** A plan for this date and depot (every active van at the depot, the day's open orders). */
export async function createPlan(date: string, depotId: string): Promise<ActionResult<PlanDetail>> {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(date)) throw new Error("bad date");
  check(depotId);
  return callApi<PlanDetail>("POST", "/v1/plans", { date, depotId });
}

/** Starts the optimize job (the worker runs it); poll it with getJob. */
export async function optimizePlan(
  planId: string,
  options: Pick<OptimizeInput, "keepEdits" | "version"> = {},
): Promise<ActionResult<Job>> {
  check(planId);
  const body: OptimizeInput = {};
  if (options.keepEdits) body.keepEdits = true;
  if (options.version !== undefined) {
    checkVersion(options.version);
    body.version = options.version;
  }
  return callApi<Job>("POST", `/v1/plans/${planId}/optimize`, body);
}

export async function getJob(jobId: string): Promise<ActionResult<Job>> {
  check(jobId);
  return callApiGet<Job>(`/v1/jobs/${jobId}`);
}

export async function refreshPlanner(): Promise<void> {
  revalidatePath("/route-planner");
}

// --- Manual edits and publishing (#14) -----------------------------------------------

/** Move one order: reorder, another route, onto a route from unserved, or off its route. */
export async function editPlan(planId: string, edit: PlanEditInput): Promise<ActionResult<PlanDetail>> {
  check(planId);
  check(edit.orderId);
  if (edit.toRouteId !== null) check(edit.toRouteId);
  checkVersion(edit.version);
  if (!Number.isInteger(edit.toIndex) || edit.toIndex < 0) throw new Error("bad index");
  const { version, orderId, toRouteId, toIndex } = edit;
  return callApi<PlanDetail>("POST", `/v1/plans/${planId}/edits`, { version, orderId, toRouteId, toIndex });
}

export async function undoEdit(planId: string, version: number): Promise<ActionResult<PlanDetail>> {
  check(planId);
  checkVersion(version);
  return callApi<PlanDetail>("POST", `/v1/plans/${planId}/undo`, { version });
}

export async function publishPlan(
  planId: string,
  version: number,
  acceptViolations: boolean,
): Promise<ActionResult<PlanDetail>> {
  check(planId);
  checkVersion(version);
  return callApi<PlanDetail>("POST", `/v1/plans/${planId}/publish`, {
    version,
    acceptViolations: acceptViolations === true,
  });
}

export async function unpublishPlan(planId: string, version: number): Promise<ActionResult<PlanDetail>> {
  check(planId);
  checkVersion(version);
  return callApi<PlanDetail>("POST", `/v1/plans/${planId}/unpublish`, { version });
}

export async function setRouteDriver(
  planId: string,
  routeId: string,
  driverId: string | null,
  version: number,
): Promise<ActionResult<PlanDetail>> {
  check(planId);
  check(routeId);
  if (driverId !== null) check(driverId);
  checkVersion(version);
  return callApi<PlanDetail>("PUT", `/v1/plans/${planId}/routes/${routeId}/driver`, { version, driverId });
}
