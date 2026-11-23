/**
 * The route as the driver should see it: the server's last answer, with what the phone has
 * done since applied on top (not sent yet, or sent but not in a fresh answer yet). Pure.
 */
import type { CompleteStopRequest, DriverRoute, DriverStop, FailureReason, StopOutcome } from "@routewise/shared";

import { isStuck, type OutboxAction } from "./outbox";

/** An action the server accepted, kept on screen until a fresh answer shows it. */
export type Confirmed = {
  kind: OutboxAction["kind"];
  /** For a stop: delivered or failed. */
  outcome?: StopOutcome | null;
  routeId: string;
  stopId: string | null;
};

export type StopSync = "waiting" | "needs_attention";

export type RouteView = {
  route: DriverRoute | null;
  /** Stops with an update not on the server yet. */
  stopSync: Map<string, StopSync>;
  /** Start route is saved but not sent. */
  startWaiting: boolean;
  /** Reasons the driver chose, for stops failed on this phone. */
  failureReasons: Map<string, FailureReason>;
};

const DONE = new Set(["delivered", "failed", "skipped"]);

export function overlay(
  route: DriverRoute | null,
  actions: readonly OutboxAction[],
  confirmed: readonly Confirmed[],
): RouteView {
  const view: RouteView = {
    route,
    stopSync: new Map(),
    startWaiting: false,
    failureReasons: new Map(),
  };
  if (!route) return view;
  const mine = actions.filter((a) => a.routeId === route.id);
  const ours = confirmed.filter((c) => c.routeId === route.id);

  const startQueued = mine.some((a) => a.kind === "start_route" && a.status === "queued");
  const startSent = ours.some((c) => c.kind === "start_route");
  view.startWaiting = startQueued;
  let status = route.status;
  let startedAt = route.startedAt;
  if (route.status === "planned" && (startQueued || startSent)) {
    status = "in_progress";
    startedAt ??= new Date().toISOString();
  }

  const stops: DriverStop[] = route.stops.map((stop) => {
    const pending = mine.filter((a) => a.kind === "complete_stop" && a.stopId === stop.id);
    const attention = pending.find((a) => a.status === "needs_attention" || isStuck(a));
    const waiting = pending.find((a) => a.status === "queued" && !isStuck(a));
    if (attention) view.stopSync.set(stop.id, "needs_attention");
    else if (waiting) view.stopSync.set(stop.id, "waiting");
    const sent = ours.find((c) => c.kind === "complete_stop" && c.stopId === stop.id);
    const body = (waiting ?? attention)?.body as CompleteStopRequest | undefined;
    if (!(waiting || sent) || DONE.has(stop.status)) return stop;
    const outcome: StopOutcome = (waiting ? body?.outcome : sent?.outcome) ?? "failed";
    if (waiting && body?.failureReason) view.failureReasons.set(stop.id, body.failureReason);
    return { ...stop, status: outcome };
  });
  view.route = { ...route, status, startedAt, stops };
  return view;
}

/** Confirmed actions a fresh server answer now shows (so they can be forgotten). */
export function reflected(route: DriverRoute | null, c: Confirmed): boolean {
  if (!route || route.id !== c.routeId) return true; // another day, another route: forget
  if (c.kind === "start_route") return route.status !== "planned";
  const stop = route.stops.find((s) => s.id === c.stopId);
  return !stop || DONE.has(stop.status);
}
