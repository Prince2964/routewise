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
 * The last answer is kept on the phone (`cache`, expo-sqlite): on start it's shown at once, its
 * ETag is sent, and a route that's gone since is reported withdrawn, even after a restart. A
 * route from an earlier day is never shown.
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
import { isCurrent, withoutCustomers, type TodayCache } from "./cache";
import { deviceTodayCache } from "./deviceCache";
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
  /**
   * Something changed on the server (the outbox sent an update): refresh, but still at most once
   * every `AUTO_REFRESH_MIN_GAP_MS`. Too soon: one refresh is scheduled for when it's allowed.
   */
  refreshSoon(): void;
  dismissWithdrawn(): void;
  /**
   * The server accepted End route (#60): the saved route (customer data) is deleted, the one on
   * screen loses its customers' details, and a fresh answer is fetched.
   */
  routeEnded(): void;
};

const TodayContext = createContext<Today | null>(null);

export const TODAY_PATH = "/v1/driver/today";
export const AUTO_REFRESH_MIN_GAP_MS = 10_000;

const systemClock = () => new Date();

export function TodayProvider({
  children,
  now = systemClock,
  cache = deviceTodayCache,
}: {
  children: ReactNode;
  now?: () => Date;
  cache?: TodayCache;
}) {
  const { api, state: auth } = useAuth();
  const userId = auth.status === "signedIn" ? auth.session.user.id : "";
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
  const confirmedAt = useRef<Date | null>(null);
  const live = useRef(true);
  const store = useRef({ cache, userId });
  store.current = { cache, userId };

  /** A route from an earlier day (the app stayed open past midnight) is never shown. */
  const dropOldDay = useCallback(() => {
    const body = latest.current;
    if (!body || !confirmedAt.current) return;
    if (isCurrent(body, confirmedAt.current, clock.current())) return;
    latest.current = null;
    etag.current = null;
    setState((s) => ({ ...s, data: null, withdrawn: null, error: null, updatedAt: null }));
  }, []);

  const request = useCallback(
    (pulled: boolean): Promise<void> => {
      if (inFlight.current) {
        // One request at a time: a pull during an automatic refresh shows the spinner and
        // waits for the same answer.
        if (pulled) setState((s) => ({ ...s, pulling: true }));
        return inFlight.current;
      }
      lastStartedAt.current = Date.now();
      dropOldDay();
      setState((s) => ({ ...s, refreshing: true, pulling: pulled }));
      const run = (async () => {
        try {
          const res = await api.getConditional<DriverToday>(TODAY_PATH, etag.current);
          if (!live.current) return;
          if (res.notModified) {
            confirmedAt.current = clock.current();
            void store.current.cache.touch(store.current.userId);
            setState((s) => ({ ...s, loading: false, error: null, updatedAt: confirmedAt.current }));
            return;
          }
          const previous = latest.current;
          const body = res.body;
          latest.current = body;
          etag.current = res.etag;
          confirmedAt.current = clock.current();
          void store.current.cache.save(store.current.userId, body, res.etag);
          const gone = withdrawnRoute(previous, body);
          setState((s) => ({
            ...s,
            data: body,
            // A withdrawal stays on screen until dismissed, or until the day changes.
            withdrawn: gone ?? (s.withdrawn && previous?.date === body.date ? s.withdrawn : null),
            loading: false,
            error: null,
            updatedAt: confirmedAt.current,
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
    [api, dropOldDay],
  );

  const soon = useRef<ReturnType<typeof setTimeout> | null>(null);
  const refreshSoon = useCallback(() => {
    const last = lastStartedAt.current;
    const wait = last === null ? 0 : AUTO_REFRESH_MIN_GAP_MS - (Date.now() - last);
    if (wait <= 0) {
      void request(false);
      return;
    }
    if (soon.current) return; // one is already scheduled
    soon.current = setTimeout(() => {
      soon.current = null;
      if (live.current) void request(false);
    }, wait);
  }, [request]);

  const autoRefresh = useCallback(() => {
    const last = lastStartedAt.current;
    if (last !== null && Date.now() - last < AUTO_REFRESH_MIN_GAP_MS) return;
    void request(false);
  }, [request]);

  useEffect(() => {
    // Nothing (no cache, no request) until we know who the driver is.
    if (!userId) return;
    live.current = true;
    // The saved route first (instant, and offline), then ask the server with its ETag.
    void (async () => {
      const saved = await store.current.cache.load(store.current.userId);
      if (!live.current) return;
      if (saved && !latest.current) {
        latest.current = saved.body;
        etag.current = saved.etag;
        confirmedAt.current = saved.savedAt;
        setState((s) => ({ ...s, data: saved.body, loading: false, updatedAt: saved.savedAt }));
      }
      autoRefresh();
    })();
    const sub = AppState.addEventListener("change", (next) => {
      if (next === "active") autoRefresh();
    });
    return () => {
      live.current = false;
      sub.remove();
      if (soon.current) clearTimeout(soon.current);
      soon.current = null;
    };
  }, [autoRefresh, userId]);

  const refresh = useCallback(() => request(true), [request]);
  const dismissWithdrawn = useCallback(() => setState((s) => ({ ...s, withdrawn: null })), []);
  const routeEnded = useCallback(() => {
    void store.current.cache.forget(store.current.userId);
    if (latest.current) latest.current = withoutCustomers(latest.current);
    etag.current = null; // the next answer must be a full one
    setState((s) => ({ ...s, data: s.data ? withoutCustomers(s.data) : s.data }));
    refreshSoon();
  }, [refreshSoon]);
  const value = useMemo<Today>(
    () => ({ ...state, refresh, refreshSoon, dismissWithdrawn, routeEnded }),
    [state, refresh, refreshSoon, dismissWithdrawn, routeEnded],
  );
  return <TodayContext.Provider value={value}>{children}</TodayContext.Provider>;
}

export function useToday(): Today {
  const today = useContext(TodayContext);
  if (!today) throw new Error("useToday must be used inside <TodayProvider>");
  return today;
}
