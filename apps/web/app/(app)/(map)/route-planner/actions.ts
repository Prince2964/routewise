"use server";

import type { Job, PlanDetail } from "@routewise/shared";
import { revalidatePath } from "next/cache";

import type { ActionResult } from "@/lib/action-result";
import { callApi, callApiGet } from "@/lib/server-action";

function check(id: string): void {
  if (!/^[0-9a-f-]{36}$/i.test(id)) throw new Error("bad id");
}

/** A plan for this date and depot (every active van at the depot, the day's open orders). */
export async function createPlan(date: string, depotId: string): Promise<ActionResult<PlanDetail>> {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(date)) throw new Error("bad date");
  check(depotId);
  return callApi<PlanDetail>("POST", "/v1/plans", { date, depotId });
}

/** Starts the optimize job (the worker runs it); poll it with getJob. */
export async function optimizePlan(planId: string): Promise<ActionResult<Job>> {
  check(planId);
  return callApi<Job>("POST", `/v1/plans/${planId}/optimize`, {});
}

export async function getJob(jobId: string): Promise<ActionResult<Job>> {
  check(jobId);
  return callApiGet<Job>(`/v1/jobs/${jobId}`);
}

export async function refreshPlanner(): Promise<void> {
  revalidatePath("/route-planner");
}
