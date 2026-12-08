import type { PlanDetail } from "@routewise/shared";
import { Eye, FlaskConical } from "lucide-react";
import Link from "next/link";

import { FloatingPanel } from "@/components/rw/floating-panel";

export const VIEW_ONLY_NOTE = "Live demo plan, view only.";
export const PRACTICE_NOTE =
  "Practice plan: optimize, drag stops and publish freely. It never reaches the drivers or the live vans, and it resets every night.";

/**
 * The public demo (#20): a live plan (the simulator drives it) is view only for visitors, with
 * a link to the practice plan; the practice plan says what it is.
 */
export function DemoPlanNote({ plan, practiceHref }: { plan: PlanDetail | null; practiceHref: string | null }) {
  if (plan?.viewOnly) {
    return (
      <FloatingPanel
        className="pointer-events-auto flex max-w-md items-center gap-2 px-4 py-2.5 text-sm"
        role="note"
        data-testid="demo-view-only"
      >
        <Eye aria-hidden className="size-4 shrink-0 text-muted-foreground" />
        <span>
          {VIEW_ONLY_NOTE}{" "}
          {practiceHref ? (
            <Link href={practiceHref} className="font-medium text-brand underline-offset-2 hover:underline">
              Try editing in the practice plan →
            </Link>
          ) : (
            "Try editing in the practice plan."
          )}
        </span>
      </FloatingPanel>
    );
  }
  if (plan?.demoKind === "practice") {
    return (
      <FloatingPanel
        className="pointer-events-auto flex max-w-md items-start gap-2 px-4 py-2.5 text-sm"
        role="note"
        data-testid="demo-practice"
      >
        <FlaskConical aria-hidden className="mt-0.5 size-4 shrink-0 text-brand" />
        <span>{PRACTICE_NOTE}</span>
      </FloatingPanel>
    );
  }
  return null;
}

/** The Route Planner's link to a practice plan. */
export function practicePlanHref(date: string, planId: string, depotId?: string): string {
  const q = new URLSearchParams({ date, plan: planId });
  if (depotId) q.set("depot", depotId);
  return `/route-planner?${q}`;
}
