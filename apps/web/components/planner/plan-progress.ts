"use client";

import type { PlanDetail, PlanProgress } from "@routewise/shared";

/**
 * One poll of a published plan's progress (#17), instead of reloading the whole plan:
 * - same version: `apply` it (the planner merges it with `withProgress`);
 * - another version or status (a dispatcher changed the plan), or the session ran out: `reload`
 *   the page, which also renews the session;
 * - anything else (offline, a server error): keep what's shown; the next poll tries again.
 */
export async function pollProgress(
  plan: Pick<PlanDetail, "id" | "version" | "status"> | null,
  reload: () => void,
  apply: (p: PlanProgress) => void,
  fetchImpl: typeof fetch = fetch,
): Promise<void> {
  if (!plan) return;
  let res: Response;
  try {
    // no-cache: the browser revalidates with the ETag, so an unchanged plan is an empty 304.
    res = await fetchImpl(`/api/plans/${plan.id}/progress`, { cache: "no-cache", headers: { accept: "application/json" } });
  } catch {
    return;
  }
  if (res.status === 401) return reload();
  if (!res.ok) return;
  const p = (await res.json().catch(() => null)) as PlanProgress | null;
  if (!p || p.planId !== plan.id) return;
  if (p.version !== plan.version || p.status !== plan.status) return reload();
  apply(p);
}
