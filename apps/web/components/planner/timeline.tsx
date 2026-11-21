"use client";

import { routeStyle } from "@routewise/shared";
import { Clock } from "lucide-react";
import { useEffect, useState } from "react";

import { FloatingPanel } from "@/components/rw/floating-panel";
import { clock, formatDay } from "@/lib/format";
import {
  axisPercent,
  type NumberedRoute,
  secondsIST,
  timelineAxis,
  windowBrackets,
} from "@/lib/planner";
import { cn } from "@/lib/utils";

/** "Now" in India, refreshed every minute (only on today's plan). */
function useNow(enabled: boolean): number | null {
  const [now, setNow] = useState<number | null>(null);
  useEffect(() => {
    if (!enabled) return;
    const tick = () => setNow(secondsIST());
    tick();
    const t = setInterval(tick, 60_000);
    return () => clearInterval(t);
  }, [enabled]);
  return enabled ? now : null;
}

/** One bar per van across the day; the selected route shows its stops' time windows. */
export function Timeline({
  className,
  routes,
  selectedId,
  onSelect,
  date,
  isToday,
}: {
  className?: string;
  routes: NumberedRoute[];
  selectedId: string | null;
  onSelect: (id: string) => void;
  date: string;
  isToday: boolean;
}) {
  const selected = routes.find((r) => r.route.id === selectedId) ?? null;
  const brackets = windowBrackets(selected?.route ?? null);
  const axis = timelineAxis(
    routes.map((r) => r.route),
    brackets.flat(),
  );
  const now = useNow(isToday);
  const showNow = now !== null && now >= axis.start && now <= axis.end;
  const x = (s: number) => `${axisPercent(axis, s)}%`;

  return (
    <FloatingPanel
      className={cn("flex max-h-[34vh] min-h-0 flex-col px-4 pt-3 pb-3", className)}
      data-map-avoid="bottom"
      aria-label="Timeline"
      data-testid="timeline"
    >
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
        <Clock aria-hidden className="size-4 text-brand" />
        <h2 className="font-semibold">Timeline · {formatDay(date)}</h2>
        <span className="text-muted-foreground tabular-nums">
          {clock(axis.start)} – {clock(axis.end)}
        </span>
        {selected ? (
          <span className="ml-auto text-xs text-muted-foreground">
            <span aria-hidden className="font-mono text-foreground">
              [---]
            </span>{" "}
            Time windows (R{selected.n})
          </span>
        ) : null}
      </div>

      <div className="relative mt-2 min-h-0 flex-1 overflow-y-auto pr-5">
        {/* The now chip sits above the hour labels, which have their own row above the bars. */}
        {showNow ? (
          <div className="relative ml-9 h-5 text-[11px] tabular-nums" aria-hidden>
            <span
              className="absolute top-0 -translate-x-1/2 rounded bg-brand px-1 font-semibold text-white"
              style={{ left: x(now) }}
              data-testid="now-chip"
            >
              {clock(now)}
            </span>
          </div>
        ) : null}
        <div className="relative ml-9 h-5 text-[11px] text-muted-foreground tabular-nums" aria-hidden>
          {axis.hours.map((h) => (
            <span key={h} className="absolute top-0 -translate-x-1/2" style={{ left: x(h) }}>
              {clock(h)}
            </span>
          ))}
        </div>

        <ul className="relative">
          {routes.map(({ n, route }) => {
            const { color, dashed } = routeStyle(n);
            const isSel = route.id === selectedId;
            const start = route.plannedStartS;
            const end = route.plannedEndS;
            return (
              <li key={route.id}>
                <button
                  type="button"
                  onClick={() => onSelect(route.id)}
                  aria-pressed={isSel}
                  className={cn(
                    "flex h-[18px] w-full items-center rounded text-left",
                    isSel && "bg-brand-subtle",
                  )}
                  data-testid={`timeline-row-${n}`}
                >
                  <span
                    className={cn(
                      "w-9 shrink-0 pl-1 text-[11px] tabular-nums",
                      isSel ? "font-bold" : "text-muted-foreground",
                    )}
                  >
                    R{n}
                    <span className="sr-only">
                      {start !== null && end !== null ? `, ${clock(start)} to ${clock(end)}` : ""}
                    </span>
                  </span>
                  <span className="relative h-full flex-1">
                    {start !== null && end !== null ? (
                      <span
                        className={cn(
                          "absolute top-1/2 h-2 -translate-y-1/2 rounded-full",
                          dashed && "outline-1 outline-offset-1 outline-dashed",
                          (route.overCapacity > 0 || route.overShiftS > 0) &&
                            "ring-2 ring-status-failed ring-offset-1",
                        )}
                        data-testid={route.overCapacity > 0 || route.overShiftS > 0 ? "timeline-problem" : undefined}
                        style={{
                          left: x(start),
                          width: `calc(${x(end)} - ${x(start)})`,
                          backgroundColor: color,
                          outlineColor: dashed ? color : undefined,
                        }}
                      />
                    ) : null}
                    {route.stops.map((s) =>
                      s.plannedArrivalS !== null ? (
                        <span
                          key={s.id}
                          aria-hidden
                          className={cn(
                            "absolute top-1/2 -translate-y-1/2",
                            s.lateness === "late" ? "h-3 w-0.5 bg-status-failed" : "h-1 w-px bg-white/90",
                          )}
                          style={{ left: x(s.plannedArrivalS) }}
                        />
                      ) : null,
                    )}
                    {isSel
                      ? brackets.map(([a, b]) => (
                          <span
                            key={`${a}-${b}`}
                            aria-hidden
                            className="absolute top-0 h-full rounded-[2px] border-x-2 border-dashed border-foreground/70"
                            style={{ left: x(a), width: `calc(${x(b)} - ${x(a)})` }}
                            data-testid="window-bracket"
                          />
                        ))
                      : null}
                  </span>
                </button>
              </li>
            );
          })}
          {showNow ? (
            <span
              aria-hidden
              className="pointer-events-none absolute top-0 bottom-0 w-0.5 bg-brand-accent"
              style={{ left: `calc(2.25rem + (100% - 2.25rem) * ${axisPercent(axis, now) / 100})` }}
              data-testid="now-line"
            />
          ) : null}
        </ul>
      </div>
    </FloatingPanel>
  );
}
