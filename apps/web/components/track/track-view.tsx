"use client";

import type { TrackView as Track } from "@routewise/shared";
import { CircleCheck, CircleX, Clock, Truck } from "lucide-react";
import { useEffect, useState } from "react";

import { TrackMap } from "@/components/track/track-map";
import { HEADLINES, POLL_MS, dateIn, dayLabel, detail, isFinal, seenAgo, timeIn, windowLabel } from "@/lib/track";
import { cn } from "@/lib/utils";

/** The customer's page. Refreshes every 30 s while the delivery is still to come and the tab
 * is visible; stops once it's delivered or failed. */
export function TrackViewPage({ token, initial }: { token: string; initial: Track }) {
  const [v, setV] = useState(initial);
  const [gone, setGone] = useState(false);

  useEffect(() => {
    if (isFinal(v.status) || gone) return;
    const id = setInterval(async () => {
      if (document.visibilityState !== "visible") return;
      try {
        const res = await fetch(`/api/track/${token}`, { cache: "no-store" });
        if (res.ok) setV((await res.json()) as Track);
        else if (res.status === 404 || res.status === 410) setGone(true);
      } catch {
        // Offline for a moment: the next tick tries again.
      }
    }, POLL_MS);
    return () => clearInterval(id);
  }, [token, v.status, gone]);

  const final = isFinal(v.status);
  const Icon =
    v.status === "delivered"
      ? CircleCheck
      : v.status === "failed" || v.status === "not_delivered"
        ? CircleX
        : v.status === "next"
          ? Truck
          : Clock;
  const line = detail(v, dateIn(v.timezone));
  const window = windowLabel(v.timeWindow);

  return (
    <main className="mx-auto flex min-h-dvh max-w-xl flex-col gap-4 bg-background px-4 py-6">
      <header>
        <p className="text-sm font-medium text-muted-foreground">{v.orgName}</p>
        <p className="text-xs text-muted-foreground">Order {v.orderRef}</p>
      </header>
      <section aria-live="polite" className="rounded-xl bg-card p-5 shadow-card">
        <div className="flex items-start gap-3">
          <Icon
            aria-hidden
            className={cn(
              "mt-0.5 size-7 shrink-0",
              v.status === "delivered"
                ? "text-status-on-time"
                : v.status === "failed" || v.status === "not_delivered"
                  ? "text-status-failed"
                  : "text-brand",
            )}
          />
          <div className="min-w-0">
            <h1 className="text-xl font-bold">{HEADLINES[v.status]}</h1>
            {v.completedAt && v.status === "delivered" ? (
              <p className="mt-1 text-sm text-muted-foreground">
                at {timeIn(v.completedAt, v.timezone)} on {dayLabel(v.date)}
              </p>
            ) : null}
            {line ? <p className="mt-1 text-base">{line}</p> : null}
            {window && !final ? <p className="mt-1 text-sm text-muted-foreground">Delivery window {window}</p> : null}
          </div>
        </div>
      </section>
      {v.destination && !final ? (
        <section aria-label="Map">
          <TrackMap destination={v.destination} van={v.van?.location ?? null} />
          {v.van ? (
            <p className="mt-2 text-xs text-muted-foreground">Van position updated {seenAgo(v.van.time)}.</p>
          ) : null}
        </section>
      ) : null}
      {gone ? <p className="text-sm text-muted-foreground">This link has expired.</p> : null}
      <footer className="mt-auto pt-6 text-center text-xs text-muted-foreground">Delivery tracking by RouteWise</footer>
    </main>
  );
}
