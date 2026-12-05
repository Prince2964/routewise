"use client";

import { CircleSlash, Clock, Hourglass, X } from "lucide-react";

import { FloatingPanel } from "@/components/rw/floating-panel";
import { type AlertKind, type LiveAlert, alertTitle } from "@/lib/alerts";
import { cn } from "@/lib/utils";

const KIND: Record<AlertKind, { icon: typeof Clock; className: string; label: string }> = {
  no_signal: { icon: CircleSlash, className: "border-status-failed/30 bg-status-failed-bg", label: "No signal" },
  long_idle: { icon: Hourglass, className: "border-status-delayed/30 bg-status-delayed-bg", label: "Long idle" },
  missed_window: { icon: Clock, className: "border-status-delayed/30 bg-status-delayed-bg", label: "Missed window" },
};
const ICON: Record<AlertKind, string> = {
  no_signal: "text-status-failed",
  long_idle: "text-status-delayed",
  missed_window: "text-status-delayed",
};

/** Tablet: the alerts pill with a count (the panel opens below it). */
export function AlertsPill({ count, open, onToggle }: { count: number; open: boolean; onToggle: () => void }) {
  return (
    <button
      type="button"
      onClick={onToggle}
      aria-expanded={open}
      aria-controls="live-alerts"
      data-testid="alerts-pill"
      className={cn(
        "inline-flex h-11 items-center gap-2 rounded-full px-3 text-sm font-semibold xl:hidden",
        count ? "bg-status-delayed-bg text-status-delayed" : "bg-muted text-muted-foreground",
      )}
    >
      <span aria-hidden className={cn("size-2 rounded-full", count ? "bg-status-delayed" : "bg-muted-foreground")} />
      Alerts
      <span className="rounded-full bg-card px-1.5 text-xs tabular-nums">{count}</span>
    </button>
  );
}

/** The alerts (#87): newest first; clicking one selects its van, × dismisses it. Always shown
 * on desktop; below 1280px only while the pill has it open. */
export function AlertsPanel({
  alerts,
  now,
  open,
  onPick,
  onDismiss,
}: {
  alerts: LiveAlert[];
  now: number;
  open: boolean;
  onPick: (alert: LiveAlert) => void;
  onDismiss: (alert: LiveAlert) => void;
}) {
  return (
    <FloatingPanel
      id="live-alerts"
      data-map-avoid="right"
      aria-labelledby="live-alerts-title"
      className={cn(
        "pointer-events-auto absolute top-0 right-0 z-10 max-h-full w-[320px] max-w-full min-h-0 flex-col xl:flex",
        open ? "flex" : "hidden",
      )}
      data-testid="alerts-panel"
    >
      <header className="flex items-center gap-2 border-b border-border px-4 py-3">
        <h2 id="live-alerts-title" className="text-base font-semibold">
          Alerts
        </h2>
        <span
          className={cn(
            "rounded-full px-2 text-xs leading-[22px] tabular-nums",
            alerts.length ? "bg-status-delayed-bg text-status-delayed" : "bg-muted text-muted-foreground",
          )}
        >
          {alerts.length}
        </span>
      </header>
      {alerts.length === 0 ? (
        <p className="px-4 py-4 text-sm text-muted-foreground" data-testid="alerts-empty">
          No alerts. Vans without a signal, standing still away from their stops, or missing a window show up here.
        </p>
      ) : (
        <ul className="min-h-0 flex-1 space-y-2 overflow-y-auto p-3" aria-live="polite">
          {alerts.map((a) => {
            const k = KIND[a.kind];
            const Icon = k.icon;
            return (
              <li key={a.id} className={cn("relative rounded-lg border", k.className)} data-testid="alert">
                <button
                  type="button"
                  onClick={() => onPick(a)}
                  className="flex w-full items-start gap-2.5 rounded-lg p-3 pr-10 text-left"
                >
                  <Icon aria-hidden className={cn("mt-0.5 size-4 shrink-0", ICON[a.kind])} />
                  <span className="min-w-0">
                    <span className="block text-sm font-semibold text-foreground">
                      <span className="sr-only">{k.label}: </span>
                      {alertTitle(a, now)}
                    </span>
                    <span className="mt-0.5 block truncate text-xs text-muted-foreground">
                      R{a.n} · {a.vehicle}
                      {a.driver ? ` · ${a.driver}` : ""} · since{" "}
                      {new Intl.DateTimeFormat("en-IN", {
                        timeZone: "Asia/Kolkata",
                        hour: "2-digit",
                        minute: "2-digit",
                        hour12: false,
                      }).format(a.since)}
                    </span>
                  </span>
                </button>
                <button
                  type="button"
                  aria-label={`Dismiss: ${alertTitle(a, now)}, R${a.n}`}
                  onClick={() => onDismiss(a)}
                  className="absolute top-1.5 right-1.5 flex size-8 items-center justify-center rounded-md text-muted-foreground hover:bg-card hover:text-foreground"
                >
                  <X aria-hidden className="size-4" />
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </FloatingPanel>
  );
}
