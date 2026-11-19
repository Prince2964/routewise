"use client";

import type { PlanDetail, PlanStatus } from "@routewise/shared";
import { CircleAlert, CircleCheck, LoaderCircle, Sparkles } from "lucide-react";
import { useRouter } from "next/navigation";

import { FloatingPanel } from "@/components/rw/floating-panel";
import { Button } from "@/components/ui/button";
import type { useOptimize } from "@/components/planner/use-optimize";
import { formatDay, plural } from "@/lib/format";
import { jobLabel } from "@/lib/planner";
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
}: {
  date: string;
  depotName: string;
  plan: PlanDetail | null;
  ordersForDate: number;
  optimize: ReturnType<typeof useOptimize>;
}) {
  const router = useRouter();
  const hrefWith = useHrefWith();
  const { job, starting, error, finished } = optimize;
  const running = !!job;
  const optimized = !!plan?.optimizedAt;
  const published = plan?.status === "published";
  const nothingToPlan = !plan && ordersForDate === 0;
  const result = finished?.result as { routes?: number; planned?: number; ordersAdded?: number } | null;

  return (
    <div
      className="pointer-events-none flex min-w-0 flex-wrap items-start gap-3 pr-[min(440px,46vw)]"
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
        {published ? null : (
          <Button
            onClick={() => void optimize.start()}
            disabled={running || starting || nothingToPlan}
            variant={optimized ? "outline" : "default"}
            className="h-9"
          >
            {running || starting ? (
              <LoaderCircle aria-hidden className="animate-spin" />
            ) : (
              <Sparkles aria-hidden />
            )}
            {optimized ? "Re-optimize" : "Optimize"}
          </Button>
        )}
      </FloatingPanel>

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
