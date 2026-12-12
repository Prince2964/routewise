/**
 * The outbox for the signed-in driver (#16), wired to the phone: SQLite storage, the API,
 * and the moments to try again (an action added, back in the app, back online, the backoff
 * timer). Screens use `useRouteView()` (the route with unsent actions applied) and the
 * `startRoute` / `failStop` / `deliverStop` / `endRoute` actions. A delivery's photo is uploaded before the
 * delivery is sent (deliver.ts) and deleted from the phone once the server has it.
 */
import * as Crypto from "expo-crypto";
import * as Network from "expo-network";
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
import type {
  CompleteRouteRequest,
  CompleteStopRequest,
  DriverRoute,
  DriverStop,
  FailureReason,
  PhotoUpload,
  StartRouteRequest,
} from "@routewise/shared";

import { ApiRequestError } from "../api/client";
import { useAuth } from "../auth/AuthProvider";
import { askForLocation, currentLocation } from "../location";
import { useToday } from "../today/TodayProvider";
import { deletePhoto, photoExists, uploadPhoto } from "../photos";
import { sendDelivery } from "./deliver";
import { deviceOutboxStore } from "./deviceStore";
import { isStuck, Outbox, type OutboxAction, type OutboxStore, type SendResult } from "./outbox";
import { overlay, reflected, type Confirmed, type RouteView } from "./overlay";

export type OutboxApi = {
  actions: readonly OutboxAction[];
  /** Not on the server yet (waiting or needing attention): sign-out is blocked while > 0. */
  unsent: number;
  needsAttention: readonly OutboxAction[];
  /** Still being retried but failing (not just no signal): shown with a reason and Try again. */
  stuck: readonly OutboxAction[];
  startRoute(route: DriverRoute): Promise<void>;
  failStop(route: DriverRoute, stop: DriverStop, reason: FailureReason, note: string | null): Promise<void>;
  /**
   * Delivered: `photoUri` is a photo in the app's storage (capturePhoto); cash when due; the
   * customer's code if they gave one (checked by the server when it syncs, never refused).
   */
  deliverStop(
    route: DriverRoute,
    stop: DriverStop,
    photoUri: string,
    codCollectedPaise: number | null,
    customerCode?: string | null,
  ): Promise<void>;
  /** End route (#60): only offered while nothing else is waiting to send. */
  endRoute(route: DriverRoute): Promise<void>;
  discard(id: string): Promise<void>;
  /** Send this one again now (stuck, or refused and maybe fixed since). */
  retry(id: string): Promise<void>;
};

const OutboxContext = createContext<OutboxApi | null>(null);

export type Deps = {
  store?: OutboxStore;
  uuid?: () => string;
  locate?: () => Promise<{ lat: number; lng: number } | null>;
  askLocation?: () => Promise<boolean>;
  now?: () => Date;
  photos?: {
    upload: (uri: string, up: PhotoUpload) => Promise<number>;
    exists: (uri: string) => boolean;
    remove: (uri: string) => void;
  };
};

const DEVICE_PHOTOS = {
  upload: uploadPhoto,
  exists: photoExists,
  remove: deletePhoto,
};

/** Where the phone is, for an action, except on a demo org's route (#146: no real GPS). */
function whereFor(r: DriverRoute, locate: () => Promise<{ lat: number; lng: number } | null>) {
  return r.demo ? Promise.resolve(null) : locate();
}

/** How the server's answer maps onto what the outbox does next. */
export function classify(e: unknown): SendResult {
  if (!(e instanceof ApiRequestError)) return { kind: "retry", code: "unknown" };
  if (e.code === "session_expired") return { kind: "signed_out" };
  if (e.status === 0 || e.status >= 500 || e.status === 429) return { kind: "retry", code: e.code };
  const status = e.details.find((d) => typeof d.status === "string")?.status as string | undefined;
  return { kind: "rejected", code: e.code, serverStatus: status ?? null };
}

export function OutboxProvider({ children, deps = {} }: { children: ReactNode; deps?: Deps }) {
  const { api, state: auth } = useAuth();
  const today = useToday();
  const userId = auth.status === "signedIn" ? auth.session.user.id : "";
  const [actions, setActions] = useState<readonly OutboxAction[]>([]);
  const [confirmed, setConfirmed] = useState<readonly Confirmed[]>([]);

  // Everything the outbox calls back into lives in refs: the outbox is created once.
  const ref = useRef({ api, refreshSoon: today.refreshSoon, routeEnded: today.routeEnded, deps });
  ref.current = { api, refreshSoon: today.refreshSoon, routeEnded: today.routeEnded, deps };

  const outbox = useMemo(() => {
    const store = deps.store ?? deviceOutboxStore;
    const photos = () => ref.current.deps.photos ?? DEVICE_PHOTOS;
    const post = (path: string, body: unknown) => ref.current.api.request(path, { method: "POST", body });
    return new Outbox({
        store,
        send: async (a) => {
          if (a.kind === "complete_stop") {
            return sendDelivery(a, {
              post,
              classify,
              upload: (uri, up) => photos().upload(uri, up),
              exists: (uri) => photos().exists(uri),
              savePhoto: (id, photo) => store.update(id, { photo }),
            });
          }
          const verb = a.kind === "complete_route" ? "complete" : "start";
          try {
            return { kind: "ok", body: await post(`/v1/driver/routes/${a.routeId}/${verb}`, a.body) };
          } catch (e) {
            return classify(e);
          }
        },
        onRemoved: (a) => {
          if (a.photo) photos().remove(a.photo.uri);
        },
        onChange: (list) => setActions([...list]),
        onSent: (sent) => {
          setConfirmed((c) => [
            ...c,
            ...sent.map(({ action }) => ({
              kind: action.kind,
              outcome: action.kind === "complete_stop" ? (action.body as CompleteStopRequest).outcome : null,
              codCollectedPaise:
                action.kind === "complete_stop" ? ((action.body as CompleteStopRequest).codCollectedPaise ?? null) : null,
              routeId: action.routeId,
              stopId: action.stopId,
            })),
          ]);
          // The route ended: its customers' details leave the phone (routeEnded also refreshes).
          if (sent.some(({ action }) => action.kind === "complete_route")) ref.current.routeEnded();
          else ref.current.refreshSoon();
        },
      });
  },
    // Created once: the store is fixed for the app's life (tests pass their own).
    [],
  );

  useEffect(() => {
    if (!userId) return;
    let live = true;
    void outbox.load(userId).then(() => {
      if (live) void outbox.retryNow(); // whatever was left from last time
    });
    const app = AppState.addEventListener("change", (s) => {
      if (s === "active") void outbox.retryNow();
    });
    let net: { remove(): void } | null = null;
    try {
      net = Network.addNetworkStateListener((s) => {
        if (s.isConnected && s.isInternetReachable !== false) void outbox.retryNow();
      });
    } catch {
      net = null; // no network module (tests): app foreground and timers still work
    }
    return () => {
      live = false;
      app.remove();
      net?.remove();
      outbox.stop();
    };
  }, [outbox, userId]);

  // A fresh answer that shows a sent action: stop overlaying it.
  const route = today.data?.route ?? null;
  useEffect(() => {
    setConfirmed((c) =>
      c.some((x) => reflected(route, x)) ? c.filter((x) => !reflected(route, x)) : c,
    );
  }, [route]);

  const startRoute = useCallback(
    async (r: DriverRoute) => {
      const { uuid = Crypto.randomUUID, locate = currentLocation, askLocation = askForLocation, now = () => new Date() } =
        ref.current.deps;
      const tapped = now().toISOString();
      if (!r.demo) await askLocation(); // the one place we ask: starting the day (never on a demo)
      const id = uuid();
      const body: StartRouteRequest = {
        clientActionId: id,
        startedAt: tapped,
        location: await whereFor(r, locate),
      };
      await outbox.enqueue({
        id,
        userId,
        kind: "start_route",
        routeId: r.id,
        stopId: null,
        body,
      });
    },
    [outbox, userId],
  );

  const failStop = useCallback(
    async (r: DriverRoute, stop: DriverStop, reason: FailureReason, note: string | null) => {
      const { uuid = Crypto.randomUUID, locate = currentLocation, now = () => new Date() } = ref.current.deps;
      const capturedAt = now().toISOString();
      const id = uuid();
      const body: CompleteStopRequest = {
        clientActionId: id,
        outcome: "failed",
        failureReason: reason,
        note: note?.trim() || null,
        capturedAt,
        location: await whereFor(r, locate),
      };
      await outbox.enqueue({ id, userId, kind: "complete_stop", routeId: r.id, stopId: stop.id, body });
    },
    [outbox, userId],
  );

  const deliverStop = useCallback(
    async (
      r: DriverRoute,
      stop: DriverStop,
      photoUri: string,
      codCollectedPaise: number | null,
      customerCode: string | null = null,
    ) => {
      const { uuid = Crypto.randomUUID, locate = currentLocation, now = () => new Date() } = ref.current.deps;
      const capturedAt = now().toISOString();
      const id = uuid();
      const body: CompleteStopRequest = {
        clientActionId: id,
        outcome: "delivered",
        codCollectedPaise: stop.codAmountPaise > 0 ? codCollectedPaise : null,
        customerCode,
        capturedAt,
        location: await whereFor(r, locate),
      };
      if (r.visitor) {
        // #146: a visitor's photo never leaves the phone (the server records the demo's sample
        // photo); it isn't needed after this.
        await outbox.enqueue({
          id,
          userId,
          kind: "complete_stop",
          routeId: r.id,
          stopId: stop.id,
          body,
        });
        (ref.current.deps.photos ?? DEVICE_PHOTOS).remove(photoUri);
        return;
      }
      await outbox.enqueue({
        id, userId, kind: "complete_stop", routeId: r.id, stopId: stop.id, body,
        photo: { uri: photoUri, key: null },
      });
    },
    [outbox, userId],
  );

  const endRoute = useCallback(
    async (r: DriverRoute) => {
      const { uuid = Crypto.randomUUID, locate = currentLocation, now = () => new Date() } = ref.current.deps;
      const completedAt = now().toISOString();
      const id = uuid();
      const body: CompleteRouteRequest = {
        clientActionId: id,
        completedAt,
        location: await whereFor(r, locate),
      };
      await outbox.enqueue({
        id,
        userId,
        kind: "complete_route",
        routeId: r.id,
        stopId: null,
        body,
      });
    },
    [outbox, userId],
  );

  const discard = useCallback((id: string) => outbox.discard(id), [outbox]);
  const retry = useCallback((id: string) => outbox.retry(id), [outbox]);

  const value = useMemo<OutboxApi & { confirmed: readonly Confirmed[] }>(
    () => ({
      actions,
      confirmed,
      unsent: actions.length,
      needsAttention: actions.filter((a) => a.status === "needs_attention"),
      stuck: actions.filter(isStuck),
      startRoute,
      failStop,
      deliverStop,
      endRoute,
      discard,
      retry,
    }),
    [actions, confirmed, startRoute, failStop, deliverStop, endRoute, discard, retry],
  );
  return <OutboxContext.Provider value={value}>{children}</OutboxContext.Provider>;
}

/** The outbox if there is one (screens rendered without it, in older tests, just don't offer actions). */
export function useOptionalOutbox(): OutboxApi | null {
  return useContext(OutboxContext);
}

export function useOutbox(): OutboxApi {
  const o = useContext(OutboxContext);
  if (!o) throw new Error("useOutbox must be used inside <OutboxProvider>");
  return o;
}

/** Today's route with unsent (and just-sent) actions applied. */
export function useRouteView(): RouteView {
  const today = useToday();
  const o = useContext(OutboxContext) as (OutboxApi & { confirmed: readonly Confirmed[] }) | null;
  const route = today.data?.route ?? null;
  return useMemo(
    () => overlay(route, o?.actions ?? [], o?.confirmed ?? []),
    [route, o?.actions, o?.confirmed],
  );
}
