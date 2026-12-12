// Test harness for #16: the real Auth, Today and Outbox providers over a fake server that
// remembers what the driver did (starting a route, failing a stop) and can be taken offline.
import { act, render } from "@testing-library/react-native";
import type { ReactNode } from "react";
import { AppState, type AppStateStatus } from "react-native";
import { SafeAreaProvider } from "react-native-safe-area-context";
import type { DriverRoute, DriverToday } from "@routewise/shared";

import { AuthProvider } from "../auth/AuthProvider";
import type { Session, TokenStore } from "../auth/tokens";
import { createTodayCache, memoryRowStore } from "../today/cache";
import { route as makeRoute, today } from "../today/fixtures";
import { SESSION } from "../today/testing";
import { TodayProvider } from "../today/TodayProvider";
import type { Tracker } from "../tracking/tracker";
import { TrackingProvider } from "../tracking/TrackingProvider";
import { memoryOutboxStore } from "./store";
import { OutboxProvider } from "./OutboxProvider";

export type Call = {
  method: string;
  path: string;
  body: Record<string, unknown> | null;
};

/** A server with one route. `mode`: answer normally, be unreachable, or refuse writes. */
export function fakeServer(route: DriverRoute = makeRoute({}, 3)) {
  const state = {
    route: structuredClone(route) as DriverRoute,
    version: 1,
    mode: "online" as "online" | "offline",
    /** The next write gets this error instead (then normal again). */
    refuseNext: null as null | {
      status: number;
      code: string;
      details?: unknown[];
    },
    calls: [] as Call[],
    /** Object storage: the keys uploaded to it (the phone's photos, by key). */
    stored: new Map<string, string>(),
    keys: 0,
    /** Object storage is unreachable (uploads throw). */
    storageDown: false,
    /** Stops whose updates get a 500 every time (until removed). */
    brokenStops: new Set<string>(),
    /** Customers' delivery codes (#16), by stop: every customer got "4242" unless set. */
    codes: new Map<string, { code: string; attempts: number; sends: number }>(),
  };
  const codeOf = (stopId: string) => {
    if (!state.codes.has(stopId)) state.codes.set(stopId, { code: "4242", attempts: 0, sends: 1 });
    return state.codes.get(stopId)!;
  };
  const json = (status: number, body: unknown, headers: Record<string, string> = {}) =>
    new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json", ...headers } });

  const fetchImpl = jest.fn(async (url: string | URL | Request, init?: RequestInit) => {
    const path = String(url).replace("http://api.test", "");
    const method = init?.method ?? "GET";
    const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : null;
    state.calls.push({ method, path, body });
    if (state.mode === "offline") throw new TypeError("Network request failed");
    if (path === "/v1/driver/today") {
      const etag = `"v${state.version}"`;
      const sent = (init?.headers as Record<string, string> | undefined)?.["If-None-Match"];
      if (sent === etag) return new Response(null, { status: 304, headers: { ETag: etag } });
      const answer: DriverToday = today(structuredClone(state.route));
      return json(200, answer, { ETag: etag });
    }
    if (method === "POST" && state.refuseNext) {
      const r = state.refuseNext;
      state.refuseNext = null;
      return json(r.status, { error: { code: r.code, message: "server english", requestId: null, details: r.details } });
    }
    const start = /^\/v1\/driver\/routes\/([^/]+)\/start$/.exec(path);
    if (start && method === "POST") {
      if (state.route.status === "planned") {
        state.route.status = "in_progress";
        state.route.startedAt = String(body?.startedAt ?? new Date().toISOString());
        state.version++;
      }
      return json(200, { routeId: start[1], status: "in_progress", startedAt: state.route.startedAt, syncedLate: false });
    }
    const end = /^\/v1\/driver\/routes\/([^/]+)\/complete$/.exec(path);
    if (end && method === "POST") {
      // #60: open stops become not_attempted, and the route loses its customers' details.
      if (state.route.status === "planned") {
        return json(409, { error: { code: "route_not_started", message: "x", requestId: null } });
      }
      if (state.route.status !== "completed") {
        state.route.status = "completed";
        state.route.completedAt = String(body?.completedAt ?? new Date().toISOString());
        state.route.stops = state.route.stops.map((st) => ({
          ...st,
          status: st.status === "pending" || st.status === "arrived" ? "not_attempted" : st.status,
          customerName: null,
          customerPhone: null,
          address: null,
          landmark: null,
          pincode: null,
          location: null,
          notes: null,
        }));
        state.version++;
      }
      const n = (x: string) => state.route.stops.filter((st) => st.status === x).length;
      return json(200, {
        routeId: end[1], status: "completed", completedAt: state.route.completedAt,
        delivered: n("delivered"), failed: n("failed"), notAttempted: n("not_attempted"),
        cashCollectedPaise: 0, syncedLate: false,
      });
    }
    const upload = /^\/v1\/driver\/stops\/([^/]+)\/photo-upload$/.exec(path);
    if (upload && method === "POST") {
      const key = `pod/org/${upload[1]}/${++state.keys}.jpg`;
      return json(200, { key, url: "http://s3.test/routewise-pod", fields: { key }, expiresAt: "2026-11-22T04:22:00Z", maxBytes: 1048576 });
    }
    const check = /^\/v1\/driver\/stops\/([^/]+)\/check-code$/.exec(path);
    if (check && method === "POST") {
      const c = codeOf(check[1]);
      if (c.attempts >= 3) return json(200, { result: "locked", attemptsLeft: 0 });
      if (body?.code === c.code) return json(200, { result: "matched", attemptsLeft: 3 - c.attempts });
      c.attempts++;
      return json(200, { result: c.attempts >= 3 ? "locked" : "wrong", attemptsLeft: 3 - c.attempts });
    }
    const resend = /^\/v1\/driver\/stops\/([^/]+)\/customer-code$/.exec(path);
    if (resend && method === "POST") {
      const c = codeOf(resend[1]);
      c.sends++;
      c.attempts = 0;
      c.code = String(5000 + c.sends);
      return json(200, { sentAt: "2026-11-22T04:30:00Z", sendsLeft: 3 - c.sends });
    }
    const complete = /^\/v1\/driver\/stops\/([^/]+)\/complete$/.exec(path);
    if (complete && method === "POST") {
      if (state.brokenStops.has(complete[1])) {
        return json(500, { error: { code: "internal_error", message: "x", requestId: null } });
      }
      const stop = state.route.stops.find((s) => s.id === complete[1]);
      if (!stop) return json(404, { error: { code: "not_found", message: "x", requestId: null } });
      const outcome = body?.outcome === "delivered" ? "delivered" : "failed";
      // A visitor's demo route (#146): the server stores the sample photo, none is sent.
      const sample = state.route.visitor && body?.photoKey == null;
      if (outcome === "delivered" && !sample && !state.stored.has(String(body?.photoKey))) {
        return json(409, {
          error: { code: "photo_missing", message: "x", requestId: null },
        });
      }
      stop.status = outcome;
      stop.completedAt = String(body?.capturedAt);
      if (outcome === "delivered") stop.codCollectedPaise = (body?.codCollectedPaise as number | null) ?? null;
      state.version++;
      return json(200, { stopId: stop.id, status: outcome, completedAt: stop.completedAt, failureReason: body?.failureReason ?? null, syncedLate: false });
    }
    if (path === "/v1/auth/logout") return new Response(null, { status: 204 });
    if (method === "POST" && path === "/v1/tracking/pings") {
      const n = (body?.pings as unknown[] | undefined)?.length ?? 0;
      return json(200, { received: n, stored: n, duplicates: 0, ignored: 0 });
    }
    return json(404, { error: { code: "not_found", message: "x", requestId: null } });
  }) as unknown as typeof fetch;

  /** The phone's side of photos: files on the phone, uploads to the fake storage. */
  const photos = {
    onPhone: new Set<string>(),
    deleted: [] as string[],
    upload: jest.fn(async (uri: string, up: { key: string }) => {
      if (state.mode === "offline" || state.storageDown) throw new TypeError("Network request failed");
      state.stored.set(up.key, uri);
      return 204;
    }),
    exists: (uri: string) => photos.onPhone.has(uri),
    remove: (uri: string) => {
      photos.onPhone.delete(uri);
      photos.deleted.push(uri);
    },
  };

  return {
    state,
    photos,
    fetchImpl,
    /** The outbox's writes (not sign-in, not the screen's code checks and resends). */
    writes: () =>
      state.calls.filter((c) => c.method === "POST" && !c.path.startsWith("/v1/auth") && !/-code$/.test(c.path)),
    /** The Delivered screen's code checks and resends. */
    codeCalls: () => state.calls.filter((c) => c.method === "POST" && /-code$/.test(c.path)),
  };
}

let appStateListeners: ((s: AppStateStatus) => void)[] = [];
// Client action IDs: unique across renders, like randomUUID on a phone (reset per test).
let uuidCount = 0;

/** Call in beforeEach: fake timers and a controllable AppState. */
export function useFakeApp(now = new Date(2026, 10, 22, 9, 42)) {
  jest.useFakeTimers({ now });
  setAppState("active");
  appStateListeners = [];
  uuidCount = 0;
  jest.spyOn(AppState, "addEventListener").mockImplementation((type, listener) => {
    if (type === "change") appStateListeners.push(listener as (s: AppStateStatus) => void);
    return {
      remove: () => {
        appStateListeners = appStateListeners.filter((l) => l !== listener);
      },
    } as ReturnType<typeof AppState.addEventListener>;
  });
}

/** Where the app is: tests start in the foreground. */
function setAppState(s: AppStateStatus) {
  Object.defineProperty(AppState, "currentState", { value: s, configurable: true, writable: true });
}

export async function backInTheApp() {
  setAppState("active");
  await act(async () => {
    for (const l of [...appStateListeners]) l("active");
  });
  await settle();
}

/** The driver switches away (or the screen goes off). */
export async function toTheBackground() {
  setAppState("background");
  await act(async () => {
    for (const l of [...appStateListeners]) l("background");
  });
  await settle();
}

export async function settle(ms = 500) {
  await act(() => jest.advanceTimersByTimeAsync(ms));
}

function tokens(): TokenStore {
  let current: Session | null = SESSION;
  return {
    load: async () => current,
    save: async (s) => void (current = s),
    clear: async () => void (current = null),
  };
}

/** What survives between renders on one phone: the outbox rows and the saved route. */
export function newPhone() {
  return { store: memoryOutboxStore(), cache: createTodayCache(memoryRowStore()) };
}

export async function renderOnPhone(
  ui: ReactNode,
  server: ReturnType<typeof fakeServer>,
  opts: {
    phone?: ReturnType<typeof newPhone>;
    locate?: () => Promise<{ lat: number; lng: number } | null>;
    /**
     * Location sharing (#17): wraps the screen in a TrackingProvider with this tracker; `null`
     * is a build without the native modules.
     */
    tracker?: Tracker | null;
  } = {},
) {
  const phone = opts.phone ?? newPhone();
  const store = phone.store;
  const locate = jest.fn(opts.locate ?? (async () => ({ lat: 28.53, lng: 77.22 })));
  const askLocation = jest.fn(async () => true);
  const uuid = () => `00000000-0000-4000-8000-${String(++uuidCount).padStart(12, "0")}`;
  await render(
    <SafeAreaProvider
      initialMetrics={{ frame: { x: 0, y: 0, width: 360, height: 760 }, insets: { top: 0, left: 0, right: 0, bottom: 0 } }}
    >
      <AuthProvider tokens={tokens()} baseUrl="http://api.test" fetchImpl={server.fetchImpl} forgetLocalData={async () => undefined}>
        <TodayProvider cache={phone.cache}>
          <OutboxProvider deps={{ store, uuid, locate, askLocation, photos: server.photos }}>
            {opts.tracker !== undefined ? (
              <TrackingProvider tracker={opts.tracker}>{ui}</TrackingProvider>
            ) : (
              ui
            )}
          </OutboxProvider>
        </TodayProvider>
      </AuthProvider>
    </SafeAreaProvider>,
  );
  await settle();
  return { store, locate, askLocation };
}
