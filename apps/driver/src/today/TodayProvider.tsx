/**
 * Today's route for the signed-in driver, shared by the route list and the stop screens.
 *
 * Refreshes on start, when the app comes back to the foreground, and on pull to refresh, with
 * the last ETag (an unchanged route costs one empty 304 on a slow network). A failed refresh
 * keeps the route on screen and marks it offline.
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
  refreshing: boolean;
  /** The last refresh failed (offline, server down): `data` may be out of date. */
  error: ApiRequestError | null;
  /** When `data` was last confirmed by the server (phone clock). */
  updatedAt: Date | null;
};

export type Today = TodayState & {
  refresh(): Promise<void>;
  dismissWithdrawn(): void;
};

const TodayContext = createContext<Today | null>(null);

export const TODAY_PATH = "/v1/driver/today";

export function TodayProvider({ children, now = () => new Date() }: { children: ReactNode; now?: () => Date }) {
  const { api } = useAuth();
  const [state, setState] = useState<TodayState>({
    data: null,
    withdrawn: null,
    loading: true,
    refreshing: false,
    error: null,
    updatedAt: null,
  });
  const etag = useRef<string | null>(null);
  const latest = useRef<DriverToday | null>(null);
  const inFlight = useRef<Promise<void> | null>(null);
  const live = useRef(true);

  const refresh = useCallback((): Promise<void> => {
    // One refresh at a time: pull to refresh while the foreground refresh runs waits for it.
    inFlight.current ??= (async () => {
      setState((s) => ({ ...s, refreshing: true }));
      try {
        const res = await api.getConditional<DriverToday>(TODAY_PATH, etag.current);
        if (!live.current) return;
        if (res.notModified) {
          setState((s) => ({ ...s, loading: false, refreshing: false, error: null, updatedAt: now() }));
          return;
        }
        const previous = latest.current;
        const body = res.body;
        latest.current = body;
        etag.current = res.etag;
        const gone = withdrawnRoute(previous, body);
        setState((s) => ({
          data: body,
          // A withdrawal stays on screen until dismissed, or until the day changes.
          withdrawn: gone ?? (s.withdrawn && previous?.date === body.date ? s.withdrawn : null),
          loading: false,
          refreshing: false,
          error: null,
          updatedAt: now(),
        }));
      } catch (e) {
        if (!live.current) return;
        const error =
          e instanceof ApiRequestError ? e : new ApiRequestError(0, "unknown", String(e));
        setState((s) => ({ ...s, loading: false, refreshing: false, error }));
      } finally {
        inFlight.current = null;
      }
    })();
    return inFlight.current;
  }, [api, now]);

  useEffect(() => {
    live.current = true;
    void refresh();
    const sub = AppState.addEventListener("change", (next) => {
      if (next === "active") void refresh();
    });
    return () => {
      live.current = false;
      sub.remove();
    };
  }, [refresh]);

  const value = useMemo<Today>(
    () => ({
      ...state,
      refresh,
      dismissWithdrawn: () => setState((s) => ({ ...s, withdrawn: null })),
    }),
    [state, refresh],
  );
  return <TodayContext.Provider value={value}>{children}</TodayContext.Provider>;
}

export function useToday(): Today {
  const today = useContext(TodayContext);
  if (!today) throw new Error("useToday must be used inside <TodayProvider>");
  return today;
}
