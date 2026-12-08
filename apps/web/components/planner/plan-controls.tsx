"use client";

import type { ApiErrorDetail, PlanDetail } from "@routewise/shared";
import { CircleAlert, LoaderCircle, RefreshCw, Send, Sparkles, TriangleAlert, Undo2 } from "lucide-react";
import { useEffect, useState } from "react";
import { toast } from "sonner";

import type { PlanEditor } from "@/components/planner/use-plan-editor";
import { FloatingPanel } from "@/components/rw/floating-panel";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { plural } from "@/lib/format";

/** Has the dispatcher changed the plan since it was optimized? */
export function hasEdits(plan: PlanDetail | null): boolean {
  return (
    !!plan &&
    (plan.routesDetail.some((r) => r.locked) || plan.unservedOrders.some((u) => u.reason === "removed"))
  );
}

function isTyping(target: EventTarget | null): boolean {
  const el = target as HTMLElement | null;
  return !!el && (el.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName));
}

export function UndoButton({ editor }: { editor: PlanEditor }) {
  const plan = editor.plan;
  const possible = !!plan?.undo.possible && editor.editable && !editor.busy;

  // Ctrl/Cmd+Z undoes too (not while typing in a field).
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key.toLowerCase() !== "z" || !(e.ctrlKey || e.metaKey) || e.shiftKey || isTyping(e.target)) return;
      if (!possible) return;
      e.preventDefault();
      void editor.undo();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [possible, editor]);

  if (!plan || plan.status !== "ready" || !plan.optimizedAt) return null;
  const button = (
    <Button
      variant="outline"
      className="h-9"
      onClick={() => void editor.undo()}
      disabled={!possible}
      aria-describedby={possible ? undefined : "undo-why"}
    >
      <Undo2 aria-hidden />
      Undo
    </Button>
  );
  if (possible || !plan.undo.message) return button;
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        {/* A disabled button gets no pointer events; the wrapper shows why. */}
        <span tabIndex={0} className="rounded-md">
          {button}
        </span>
      </TooltipTrigger>
      <TooltipContent id="undo-why" data-testid="undo-why">
        {plan.undo.message}
      </TooltipContent>
    </Tooltip>
  );
}

/** Optimize / Re-optimize; after manual edits it asks whether to keep them. */
export function OptimizeButton({
  plan,
  busy,
  disabled,
  onStart,
}: {
  plan: PlanDetail | null;
  busy: boolean;
  disabled: boolean;
  onStart: (options: { keepEdits?: boolean; version?: number }) => void;
}) {
  const [asking, setAsking] = useState(false);
  const optimized = !!plan?.optimizedAt;
  return (
    <>
      <Button
        onClick={() => (hasEdits(plan) ? setAsking(true) : onStart({ version: plan?.version }))}
        disabled={disabled}
        variant={optimized ? "outline" : "default"}
        className="h-9"
      >
        {busy ? <LoaderCircle aria-hidden className="animate-spin" /> : <Sparkles aria-hidden />}
        {optimized ? "Re-optimize" : "Optimize"}
      </Button>
      <AlertDialog open={asking} onOpenChange={setAsking}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Keep your changes?</AlertDialogTitle>
            <AlertDialogDescription>
              You&apos;ve edited this plan by hand. Keep my changes leaves the routes you edited (and orders you took
              off routes) as they are and re-optimizes the rest. Start over re-optimizes everything.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <Button variant="outline" onClick={() => (setAsking(false), onStart({ version: plan?.version }))}>
              Start over
            </Button>
            <AlertDialogAction onClick={() => onStart({ keepEdits: true, version: plan?.version })}>
              Keep my changes
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
}

function IssueList({ details, testId }: { details: ApiErrorDetail[]; testId: string }) {
  return (
    <ul className="max-h-64 space-y-1 overflow-y-auto text-sm" data-testid={testId}>
      {details.map((d, i) => (
        <li key={`${d.type}-${i}`} className="flex items-start gap-2 rounded-md bg-muted px-2.5 py-1.5">
          <TriangleAlert aria-hidden className="mt-0.5 size-3.5 shrink-0 text-status-failed" />
          {d.message}
        </li>
      ))}
    </ul>
  );
}

/** "Publish to drivers", with the dialogs for what blocks it and what needs a confirmation. */
export function PublishButton({ editor }: { editor: PlanEditor }) {
  const [blocked, setBlocked] = useState<ApiErrorDetail[] | null>(null);
  const [warnings, setWarnings] = useState<ApiErrorDetail[] | null>(null);
  const plan = editor.plan;
  if (!plan || plan.status !== "ready" || !plan.routesDetail.length) return null;

  async function publish(accept: boolean) {
    const r = await editor.publish(accept);
    if (!r) return;
    if (r.ok) {
      setWarnings(null);
      const n = r.data.routesDetail.length;
      toast.success(
        r.data.demoKind === "practice"
          ? `Practice plan published: ${plural(n, "route")} (no driver gets them)`
          : `Published: ${plural(n, "route")} sent to drivers`,
      );
      return;
    }
    if (r.code === "cannot_publish") setBlocked(r.details ?? [{ loc: ["plan"], message: r.message, type: "x" }]);
    if (r.code === "has_violations") setWarnings(r.details ?? []);
  }

  return (
    <>
      <Button className="h-9" onClick={() => void publish(false)} disabled={editor.busy || !editor.editable}>
        <Send aria-hidden />
        Publish to drivers
      </Button>

      <AlertDialog open={!!blocked} onOpenChange={(o) => !o && setBlocked(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>This plan can&apos;t be published yet</AlertDialogTitle>
            <AlertDialogDescription>Fix these first, then publish again.</AlertDialogDescription>
          </AlertDialogHeader>
          {blocked ? <IssueList details={blocked} testId="publish-blocks" /> : null}
          <AlertDialogFooter>
            <AlertDialogAction>OK</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      <AlertDialog open={!!warnings} onOpenChange={(o) => !o && setWarnings(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Publish with {plural(warnings?.length ?? 0, "warning")}?</AlertDialogTitle>
            <AlertDialogDescription>
              Drivers will get these routes as they are. You can still change a route&apos;s driver until it starts.
            </AlertDialogDescription>
          </AlertDialogHeader>
          {warnings ? <IssueList details={warnings} testId="publish-warnings" /> : null}
          <AlertDialogFooter>
            <AlertDialogCancel>Keep editing</AlertDialogCancel>
            <AlertDialogAction
              onClick={(e) => {
                e.preventDefault();
                void publish(true);
              }}
            >
              Publish anyway
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
}

export const UNPUBLISH_STARTED = "A driver has already started. You can't unpublish.";

export function UnpublishButton({ editor }: { editor: PlanEditor }) {
  const [asking, setAsking] = useState(false);
  if (editor.plan?.status !== "published") return null;
  // The API refuses it too (409 route_started); this says so before anyone tries.
  if (editor.plan.started) {
    return (
      <Tooltip>
        <TooltipTrigger asChild>
          {/* A disabled button gets no pointer events; the wrapper shows why. */}
          <span tabIndex={0} className="rounded-md" data-testid="unpublish-blocked">
            <Button variant="outline" className="h-9" disabled aria-describedby="unpublish-why">
              Unpublish
            </Button>
          </span>
        </TooltipTrigger>
        <TooltipContent id="unpublish-why" data-testid="unpublish-why">
          {UNPUBLISH_STARTED}
        </TooltipContent>
      </Tooltip>
    );
  }
  return (
    <>
      <Button variant="outline" className="h-9" onClick={() => setAsking(true)} disabled={editor.busy}>
        Unpublish
      </Button>
      <AlertDialog open={asking} onOpenChange={setAsking}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Unpublish this plan?</AlertDialogTitle>
            <AlertDialogDescription>
              The routes leave the drivers&apos; apps and the plan can be edited again. This only works before any
              route has started.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction
              onClick={async () => {
                const r = await editor.unpublish();
                if (r?.ok) toast.success("Unpublished: the plan can be edited again");
              }}
            >
              Unpublish
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
}

/** Someone else changed the plan: our next save would overwrite what we haven't seen. */
export function ConflictBanner({ editor }: { editor: PlanEditor }) {
  if (!editor.conflict) return null;
  return (
    <FloatingPanel
      className="pointer-events-auto flex max-w-md items-start gap-2 px-4 py-3 text-sm"
      role="alert"
      data-testid="plan-changed"
    >
      <CircleAlert aria-hidden className="mt-0.5 size-4 shrink-0 text-status-delayed" />
      <span className="flex-1">{editor.conflict}</span>
      <Button size="sm" className="h-8" onClick={editor.reload}>
        <RefreshCw aria-hidden />
        Reload
      </Button>
    </FloatingPanel>
  );
}
