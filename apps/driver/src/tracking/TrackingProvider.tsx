/**
 * When the phone shares its location (#17): exactly while today's route, with the driver's
 * unsent actions applied (`useRouteView`), is in progress. So Start route turns it on at once
 * (even offline), End route and signing out turn it off, and opening the app turns it back on
 * if Android or the driver closed it. Changes are made only with the app on screen (Android
 * won't start a location service from the background).
 *
 * While the app is open it also sends the buffered pings every 10 s; in the background the
 * location callback sends them (see tracker.ts).
 *
 * `useTrackingProblem()` is "location" when tracking should run but can't (location
 * permission refused or location turned off): the Today screen says so.
 */
import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { AppState } from "react-native";

import { useAuth } from "../auth/AuthProvider";
import { useRouteView } from "../outbox/OutboxProvider";
import { useToday } from "../today/TodayProvider";
import { SEND_EVERY_MS, type Tracker } from "./tracker";

export type TrackingProblem = "location" | null;

const ProblemContext = createContext<TrackingProblem>(null);

/** The phone's tracker, loaded only when used (tests pass their own). */
function deviceTracker(): Tracker {
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  return (require("./device") as typeof import("./device")).tracker;
}

export function TrackingProvider({ children, tracker: given }: { children: ReactNode; tracker?: Tracker }) {
  const tracker = useRef(given ?? deviceTracker()).current;
  const { api, state } = useAuth();
  const today = useToday();
  const view = useRouteView();
  const userId = state.status === "signedIn" ? state.session.user.id : "";
  const [problem, setProblem] = useState<TrackingProblem>(null);

  const apiRef = useRef(api);
  apiRef.current = api;
  useEffect(() => {
    if (!userId) return;
    tracker.setSession({
      userId,
      post: (path, body) => apiRef.current.request(path, { method: "POST", body }),
    });
    return () => tracker.setSession(null);
  }, [tracker, userId]);

  const loaded = !today.loading;
  const routeId = view.route?.id ?? null;
  const shouldTrack = view.route?.status === "in_progress";

  useEffect(() => {
    // Until the saved route (or the server's) is in, we don't know: change nothing.
    if (!userId || !loaded) return;
    let live = true;
    const sync = () => {
      if (AppState.currentState !== "active") return;
      if (shouldTrack && routeId) {
        tracker.ensure(userId, routeId).then(
          () => live && setProblem(null),
          () => live && setProblem("location"),
        );
      } else {
        setProblem(null);
        tracker.stop().catch(() => undefined);
      }
    };
    sync();
    const sub = AppState.addEventListener("change", (s) => {
      if (s === "active") sync(); // also picks up permission given in Settings meanwhile
    });
    return () => {
      live = false;
      sub.remove();
    };
  }, [tracker, userId, loaded, shouldTrack, routeId]);

  // Signing out (this provider goes with the login): stop sharing the location.
  useEffect(
    () => () => {
      tracker.stop().catch(() => undefined);
    },
    [tracker],
  );

  // While the app is open: send what's buffered (timers only run in the foreground).
  useEffect(() => {
    if (!userId) return;
    const send = () => {
      if (AppState.currentState === "active") tracker.send().catch(() => undefined);
    };
    send();
    const timer = setInterval(send, SEND_EVERY_MS);
    const sub = AppState.addEventListener("change", (s) => s === "active" && send());
    return () => {
      clearInterval(timer);
      sub.remove();
    };
  }, [tracker, userId]);

  return <ProblemContext.Provider value={problem}>{children}</ProblemContext.Provider>;
}

export function useTrackingProblem(): TrackingProblem {
  return useContext(ProblemContext);
}
