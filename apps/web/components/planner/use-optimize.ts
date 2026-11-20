"use client";

import type { Job, OptimizeInput, PlanDetail } from "@routewise/shared";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import type { ActionResult } from "@/lib/action-result";
import { isActive } from "@/lib/planner";
import { runAction } from "@/lib/run-action";
import { useHrefWith } from "@/lib/use-href";

export type PlannerActions = {
  createPlan: (date: string, depotId: string) => Promise<ActionResult<PlanDetail>>;
  optimizePlan: (
    planId: string,
    options?: Pick<OptimizeInput, "keepEdits" | "version">,
  ) => Promise<ActionResult<Job>>;
  getJob: (jobId: string) => Promise<ActionResult<Job>>;
  refreshPlanner: () => Promise<void>;
};

export const POLL_MS = 1000;

/**
 * Optimize / Re-optimize: creates the plan first if there's none, starts the job, and polls
 * it until it finishes, then reloads the page data. A job already running when the page opens
 * (another tab, or a reload) is picked up and followed too.
 */
export function useOptimize({
  plan,
  date,
  depotId,
  actions,
}: {
  plan: PlanDetail | null;
  date: string;
  depotId: string;
  actions: PlannerActions;
}) {
  const router = useRouter();
  const hrefWith = useHrefWith();
  const [job, setJob] = useState<Job | null>(isActive(plan?.latestJob) ? plan!.latestJob : null);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [finished, setFinished] = useState<Job | null>(null);

  useEffect(() => {
    if (!job || !isActive(job)) return;
    const t = setTimeout(async () => {
      const r = await runAction(() => actions.getJob(job.id));
      if (!r.ok) {
        setError(r.message);
        setJob(null);
        return;
      }
      if (isActive(r.data)) {
        setJob(r.data);
        return;
      }
      setJob(null);
      if (r.data.status === "failed") setError(r.data.error ?? "Optimization failed");
      else setFinished(r.data);
      await actions.refreshPlanner();
      router.refresh();
    }, POLL_MS);
    return () => clearTimeout(t);
  }, [job, actions, router]);

  /** `keepEdits`: after manual edits, keep them; `version`: what the dispatcher saw. */
  async function start(options: Pick<OptimizeInput, "keepEdits" | "version"> = {}) {
    setStarting(true);
    setError(null);
    setFinished(null);
    try {
      let planId = plan?.id;
      if (!planId) {
        const created = await runAction(() => actions.createPlan(date, depotId));
        if (!created.ok) {
          setError(created.fieldErrors.depotId ?? created.message);
          return;
        }
        planId = created.data.id;
      }
      const id = planId;
      const r = await runAction(() => actions.optimizePlan(id, plan ? options : {}));
      if (!r.ok) {
        setError(r.message);
        return;
      }
      setJob(r.data);
      // A new plan: show it (the page picks up the running job and keeps polling).
      if (!plan) router.replace(hrefWith({ plan: id, route: null }), { scroll: false });
    } finally {
      setStarting(false);
    }
  }

  return { job, starting, error, finished, start, dismiss: () => setFinished(null) };
}
