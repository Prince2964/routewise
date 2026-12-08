"use client";

import type { PlanDetail, PlanEditInput } from "@routewise/shared";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { toast } from "sonner";

import type { ActionResult } from "@/lib/action-result";
import { numberRoutes } from "@/lib/planner";
import { applyMove, isNoop, type Move, moveLabel } from "@/lib/planner-edits";
import { runAction } from "@/lib/run-action";

export type EditorActions = {
  editPlan: (planId: string, edit: PlanEditInput) => Promise<ActionResult<PlanDetail>>;
  undoEdit: (planId: string, version: number) => Promise<ActionResult<PlanDetail>>;
  publishPlan: (planId: string, version: number, accept: boolean) => Promise<ActionResult<PlanDetail>>;
  unpublishPlan: (planId: string, version: number) => Promise<ActionResult<PlanDetail>>;
  setRouteDriver: (
    planId: string,
    routeId: string,
    driverId: string | null,
    version: number,
  ) => Promise<ActionResult<PlanDetail>>;
};

type Failure = Extract<ActionResult<PlanDetail>, { ok: false }>;

/**
 * Manual edits (#14). The plan shown is the newest of what the page loaded and what the API
 * last returned (by version), with the edit in flight applied on top so a drag lands at once.
 * One change at a time; a stale version ("plan changed") asks for a reload instead.
 */
export function usePlanEditor(serverPlan: PlanDetail | null, actions: EditorActions) {
  const router = useRouter();
  const [local, setLocal] = useState<PlanDetail | null>(null);
  const [optimistic, setOptimistic] = useState<PlanDetail | null>(null);
  const [busy, setBusy] = useState(false);
  const [conflict, setConflict] = useState<string | null>(null);

  // Our copy only while it's newer: at the same version the server's is as fresh or fresher
  // (driver progress changes it without a new version, #71).
  const base =
    local && serverPlan && local.id === serverPlan.id && local.version > serverPlan.version ? local : serverPlan;
  const plan = optimistic ?? base;
  // A live demo plan (#20) is view only for visitors: the API refuses every change.
  const editable = base?.status === "ready" && !base.viewOnly && !conflict;

  // The undo in a toast runs later: it needs the plan as it is then.
  const latest = useRef(base);
  useEffect(() => {
    latest.current = base;
  }, [base]);

  const run = useCallback(
    async (
      call: (p: PlanDetail) => Promise<ActionResult<PlanDetail>>,
      { preview, quiet }: { preview?: PlanDetail; quiet?: (f: Failure) => boolean } = {},
    ): Promise<ActionResult<PlanDetail> | null> => {
      const current = latest.current;
      if (!current) return null;
      setBusy(true);
      if (preview) setOptimistic(preview);
      try {
        const r = await runAction(() => call(current));
        if (r.ok) {
          setLocal(r.data);
          latest.current = r.data;
          return r;
        }
        if (r.code === "plan_changed") setConflict(r.message);
        else if (!quiet?.(r)) toast.error(r.message);
        return r;
      } finally {
        setOptimistic(null);
        setBusy(false);
      }
    },
    [],
  );

  const undo = useCallback(async () => {
    const r = await run((p) => actions.undoEdit(p.id, p.version));
    // Its own id: from a toast's Undo, the edit's toast is closing and would swallow an update.
    if (r?.ok) toast.success("Undone", { id: "plan-undo" });
  }, [run, actions]);

  const move = useCallback(
    async (m: Move) => {
      const current = latest.current;
      if (!current || busy || current.status !== "ready" || isNoop(current, m)) return;
      const label = moveLabel(current, numberRoutes(current.routesDetail), m);
      const r = await run(
        (p) => actions.editPlan(p.id, { version: p.version, orderId: m.orderId, toRouteId: m.toRouteId, toIndex: m.toIndex }),
        { preview: applyMove(current, m) },
      );
      if (r?.ok) {
        toast.success(label, { id: "plan-edit", action: { label: "Undo", onClick: () => void undo() } });
      }
    },
    [busy, run, actions, undo],
  );

  const setDriver = useCallback(
    (routeId: string, driverId: string | null) =>
      run((p) => actions.setRouteDriver(p.id, routeId, driverId, p.version)),
    [run, actions],
  );

  /** Publish; cannot_publish / has_violations come back for the dialog (no toast). */
  const publish = useCallback(
    (accept: boolean) =>
      run((p) => actions.publishPlan(p.id, p.version, accept), {
        quiet: (f) => f.code === "cannot_publish" || f.code === "has_violations",
      }),
    [run, actions],
  );

  const unpublish = useCallback(() => run((p) => actions.unpublishPlan(p.id, p.version)), [run, actions]);

  const reload = useCallback(() => {
    setConflict(null);
    setLocal(null);
    router.refresh();
  }, [router]);

  return { plan, busy, editable, conflict, move, undo, setDriver, publish, unpublish, reload };
}

export type PlanEditor = ReturnType<typeof usePlanEditor>;
