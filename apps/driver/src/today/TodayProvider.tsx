/**
 * Today's route for the signed-in driver, shared by the route list and the stop screens.
 *
 * When it asks the server, and nothing else:
 * - once on start;
 * - when the driver pulls to refresh (always, but it joins a request already in flight);
 * - when the app comes back to the foreground, unless a request started in the last
 *   `AUTO_REFRESH_MIN_GAP_MS`.
 * Only one request is ever in flight. A refresh changes state, so `refresh` must never depend on
 * state or on anything recreated per render: the effects that call it would run again and
 * refresh again (that was a once-a-second loop on real phones).
 *
 * It sends the last ETag (an unchanged route costs one empty 304 on a slow network). A failed
 * refresh keeps the route on screen and marks it offline.
 *
 * Kept in memory for now; #15 PR 4 stores the last response on the phone (expo-sqlite), so a
 * route can also be shown, and found withdrawn, after the app restarts.
 */
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { AppState } from "react-native";
import type { DriverRoute, DriverToday } from "@routewise/shared";

import { ApiRequestError } from "../api/client";
import { useAuth } from "../auth/AuthProvider";
import { withdrawnRoute } from "./model";

export type TodayState = {
  /** The last good response; null until the first one arrives. */
  data: DriverToday | null;
  /** A route this phone showed today that the server no longer gives this driver. */
  withdrawn: DriverRoute | null;
  /** First load still running (nothing to show yet). */
  loading: boolean;
  /** Any request in flight (automatic or pulled): "Checking for changes…". */
  refreshing: boolean;
  /** A request the driver pulled for is in flight: the pull-to-refresh spinner. */
  pulling: boolean;
  /** The last refresh failed (offline, server down): `data` may be out of date. */
  error: ApiRequestError | null;
  /** When `data` was last confirmed by the server (phone clock). */
  updatedAt: Date | null;
};

export type Today = TodayState & {
  /** The driver asked (pull to refresh, Check again): always refreshes. */
  refresh(): Promise<void>;
  dismissWithdrawn(): void;
};

const TodayContext = createContext<Today | null>(null);

export const TODAY_PATH = "/v1/driver/today";
export const AUTO_REFRESH_MIN_GAP_MS = 10_000;

const systemClock = () => new Date();

export function TodayProvider({
  children,
  now = systemClock,
}: {
  children: ReactNode;
  now?: () => Date;
}) {
  const { api } = useAuth();
  const [state, setState] = useState<TodayState>({
    data: null,
    withdrawn: null,
    loading: true,
    refreshing: false,
    pulling: false,
    error: null,
    updatedAt: null,
  });
  // Everything `request` reads lives in refs, so `request` (and the effects using it) never
  // change after mount.
  const clock = useRef(now);
  clock.current = now;
  const etag = useRef<string | null>(null);
  const latest = useRef<DriverToday | null>(null);
  const inFlight = useRef<Promise<void> | null>(null);
  const lastStartedAt = useRef<number | null>(null);
  const live = useRef(true);

  const request = useCallback(
    (pulled: boolean): Promise<void> => {
      if (inFlight.current) {
        // One request at a time: a pull during an automatic refresh shows the spinner and
        // waits for the same answer.
        if (pulled) setState((s) => ({ ...s, pulling: true }));
        return inFlight.current;
      }
      lastStartedAt.current = Date.now();
      setState((s) => ({ ...s, refreshing: true, pulling: pulled }));
      const run = (async () => {
        try {
          const res = await api.getConditional<DriverToday>(TODAY_PATH, etag.current);
          if (!live.current) return;
          if (res.notModified) {
            setState((s) => ({ ...s, loading: false, error: null, updatedAt: clock.current() }));
            return;
          }
          const previous = latest.current;
          const body = res.body;
          latest.current = body;
          etag.current = res.etag;
          const gone = withdrawnRoute(previous, body);
          setState((s) => ({
            ...s,
            data: body,
            // A withdrawal stays on screen until dismissed, or until the day changes.
            withdrawn: gone ?? (s.withdrawn && previous?.date === body.date ? s.withdrawn : null),
            loading: false,
            error: null,
            updatedAt: clock.current(),
          }));
        } catch (e) {
          if (!live.current) return;
          const error =
            e instanceof ApiRequestError ? e : new ApiRequestError(0, "unknown", String(e));
          setState((s) => ({ ...s, loading: false, error }));
        } finally {
          inFlight.current = null;
          // Whatever the answer (200, 304, error), the spinners stop.
          if (live.current) setState((s) => ({ ...s, refreshing: false, pulling: false }));
        }
      })();
      inFlight.current = run;
      return run;
    },
    [api],
  );

  const autoRefresh = useCallback(() => {
    const last = lastStartedAt.current;
    if (last !== null && Date.now() - last < AUTO_REFRESH_MIN_GAP_MS) return;
    void request(false);
  }, [request]);

  useEffect(() => {
    live.current = true;
    autoRefresh();
    const sub = AppState.addEventListener("change", (next) => {
      if (next === "active") autoRefresh();
    });
    return () => {
      live.current = false;
      sub.remove();
    };
  }, [autoRefresh]);

  const refresh = useCallback(() => request(true), [request]);
  const dismissWithdrawn = useCallback(() => setState((s) => ({ ...s, withdrawn: null })), []);
  const value = useMemo<Today>(
    () => ({ ...state, refresh, dismissWithdrawn }),
    [state, refresh, dismissWithdrawn],
  );
  return <TodayContext.Provider value={value}>{children}</TodayContext.Provider>;
}

export function useToday(): Today {
  const today = useContext(TodayContext);
  if (!today) throw new Error("useToday must be used inside <TodayProvider>");
  return today;
}
