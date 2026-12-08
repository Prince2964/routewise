"use client";

import type { PlanDetail, PlanStatus } from "@routewise/shared";
import { CircleAlert, CircleCheck } from "lucide-react";
import { useRouter } from "next/navigation";

import {
  ConflictBanner,
  OptimizeButton,
  PublishButton,
  UndoButton,
  UnpublishButton,
} from "@/components/planner/plan-controls";
import { DemoPlanNote } from "@/components/planner/demo-plan-note";
import type { useOptimize } from "@/components/planner/use-optimize";
import type { PlanEditor } from "@/components/planner/use-plan-editor";
import { FloatingPanel } from "@/components/rw/floating-panel";
import { formatDay, plural } from "@/lib/format";
import { jobLabel } from "@/lib/planner";
import { changeText } from "@/lib/planner-edits";
import { useHrefWith } from "@/lib/use-href";
import { cn } from "@/lib/utils";

const STATUS: Record<PlanStatus, { label: string; className: string }> = {
  draft: { label: "Draft", className: "bg-status-completed-bg text-status-completed" },
  optimizing: { label: "Optimizing", className: "bg-brand-subtle text-brand" },
  ready: { label: "Ready", className: "bg-status-on-time-bg text-status-on-time" },
  published: { label: "Published", className: "bg-brand-subtle text-brand" },
  failed: { label: "Failed", className: "bg-status-failed-bg text-status-failed" },
};

export function PlanStatusPill({ status }: { status: PlanStatus }) {
  const s = STATUS[status];
  return (
    <span
      className={cn(
        "inline-flex h-[22px] items-center gap-1.5 rounded-full px-2 text-xs font-medium",
        s.className,
      )}
      data-testid="plan-status"
    >
      <span aria-hidden className="size-1.5 rounded-full bg-current" />
      {s.label}
    </span>
  );
}

export function PlannerHeader({
  date,
  depotName,
  plan,
  ordersForDate,
  optimize,
  editor,
  practiceHref = null,
}: {
  date: string;
  depotName: string;
  plan: PlanDetail | null;
  ordersForDate: number;
  optimize: ReturnType<typeof useOptimize>;
  editor: PlanEditor;
  /** The public demo (#20): where a live plan's note sends visitors. */
  practiceHref?: string | null;
}) {
  const router = useRouter();
  const hrefWith = useHrefWith();
  const { job, starting, error, finished } = optimize;
  const running = !!job;
  const published = plan?.status === "published";
  const change = changeText(plan?.lastChange ?? null);
  const nothingToPlan = !plan && ordersForDate === 0;
  const result = finished?.result as { routes?: number; planned?: number; ordersAdded?: number } | null;

  return (
    <div
      className="pointer-events-none flex min-w-0 flex-wrap items-start gap-3 pr-[var(--cluster-space)]"
      data-map-avoid="top"
    >
      <FloatingPanel className="pointer-events-auto flex max-w-full min-w-0 flex-wrap items-center gap-x-4 gap-y-2 px-4 py-2.5">
        <div>
          <div className="flex items-center gap-2">
            <h1 className="text-[22px] leading-7 font-extrabold tracking-[-0.02em]">Route Planner</h1>
            {plan ? <PlanStatusPill status={plan.status} /> : null}
          </div>
          <p className="text-sm text-muted-foreground">
            {depotName} · Plan for {formatDay(date)}
          </p>
          {change ? (
            <p className="text-xs text-muted-foreground" data-testid="last-change">
              {change}
            </p>
          ) : null}
        </div>
        <label className="flex items-center gap-2 text-xs font-medium text-muted-foreground">
          Date
          <input
            type="date"
            value={date}
            onChange={(e) => {
              if (/^\d{4}-\d{2}-\d{2}$/.test(e.target.value)) {
                router.push(hrefWith({ date: e.target.value, plan: null, route: null }));
              }
            }}
            className="h-9 rounded-lg border border-input bg-background px-2 text-sm text-foreground tabular-nums"
          />
        </label>
        {plan?.viewOnly ? null : (
          <div className="flex flex-wrap items-center gap-2">
            <UndoButton editor={editor} />
            {published ? null : (
              <OptimizeButton
                plan={plan}
                busy={running || starting}
                disabled={running || starting || nothingToPlan || editor.busy || !!editor.conflict}
                onStart={(options) => void optimize.start(options)}
              />
            )}
            {running ? null : <PublishButton editor={editor} />}
            <UnpublishButton editor={editor} />
          </div>
        )}
      </FloatingPanel>

      <DemoPlanNote plan={plan} practiceHref={practiceHref} />
      <ConflictBanner editor={editor} />

      {job ? (
        <FloatingPanel className="pointer-events-auto w-64 px-4 py-3" aria-live="polite">
          <div className="flex justify-between text-sm">
            <span className="font-medium">{jobLabel(job)}</span>
            <span className="text-muted-foreground tabular-nums">{Math.round(job.progress * 100)}%</span>
          </div>
          <div
            role="progressbar"
            aria-label="Optimizing"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={Math.round(job.progress * 100)}
            className="mt-2 h-1.5 overflow-hidden rounded-full bg-muted"
          >
            <div
              className="h-full rounded-full bg-brand transition-[width]"
              style={{ width: `${Math.max(4, job.progress * 100)}%` }}
            />
          </div>
        </FloatingPanel>
      ) : null}

      {!job && finished && result ? (
        <FloatingPanel
          className="pointer-events-auto flex items-center gap-2 px-4 py-3 text-sm"
          role="status"
          data-testid="optimize-done"
        >
          <CircleCheck aria-hidden className="size-4 text-status-on-time" />
          <span>
            Plan ready: {plural(result.routes ?? 0, "route")}, {plural(result.planned ?? 0, "stop")}
            {result.ordersAdded ? ` · ${plural(result.ordersAdded, "order")} added` : ""}
          </span>
          <button
            type="button"
            className="ml-1 text-xs font-medium text-brand underline-offset-2 hover:underline"
            onClick={optimize.dismiss}
          >
            Dismiss
          </button>
        </FloatingPanel>
      ) : null}

      {!job && error ? (
        <FloatingPanel
          className="pointer-events-auto flex max-w-md items-start gap-2 px-4 py-3 text-sm text-status-failed"
          role="alert"
        >
          <CircleAlert aria-hidden className="mt-0.5 size-4 shrink-0" />
          <span>{error}</span>
        </FloatingPanel>
      ) : null}
    </div>
  );
}
