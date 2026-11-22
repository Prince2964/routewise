/**
 * The route on the phone across restarts (#15): shown at once, shown offline, checked with its
 * ETag, reported withdrawn when it's gone, never shown on another day, forgotten at sign-out.
 */
import { act, fireEvent, render, screen } from "@testing-library/react-native";
import { AppState, type AppStateStatus } from "react-native";
import { SafeAreaProvider } from "react-native-safe-area-context";

import { AuthProvider } from "../auth/AuthProvider";
import type { Session, TokenStore } from "../auth/tokens";
import { TodayScreen } from "../screens/TodayScreen";
import { createTodayCache, memoryRowStore, type TodayCache } from "./cache";
import { route, today } from "./fixtures";
import { fakeToday, NOW, SESSION, type Reply } from "./testing";
import { AUTO_REFRESH_MIN_GAP_MS, TodayProvider } from "./TodayProvider";

let appStateListeners: ((s: AppStateStatus) => void)[] = [];

beforeEach(() => {
  jest.useFakeTimers({ now: NOW });
  appStateListeners = [];
  jest.spyOn(AppState, "addEventListener").mockImplementation((type, listener) => {
    if (type === "change") appStateListeners.push(listener as (s: AppStateStatus) => void);
    return { remove: () => undefined } as ReturnType<typeof AppState.addEventListener>;
  });
});

afterEach(() => {
  jest.useRealTimers();
  jest.restoreAllMocks();
});

function tokens(): TokenStore {
  let current: Session | null = SESSION;
  return {
    load: async () => current,
    save: async (s) => void (current = s),
    clear: async () => void (current = null),
  };
}

/** A phone: a cache that outlives one run of the app. */
function phone() {
  const rows = memoryRowStore();
  return { rows, cache: createTodayCache(rows) };
}

async function openApp(cache: TodayCache, replies: Reply[], forget = jest.fn(async () => undefined)) {
  const fake = fakeToday(replies);
  await render(
    <SafeAreaProvider
      initialMetrics={{
        frame: { x: 0, y: 0, width: 360, height: 760 },
        insets: { top: 0, left: 0, right: 0, bottom: 0 },
      }}
    >
      <AuthProvider
        tokens={tokens()}
        baseUrl="http://api.test"
        fetchImpl={fake.fetchImpl}
        forgetLocalData={forget}
      >
        <TodayProvider cache={cache}>
          <TodayScreen onOpenStop={jest.fn()} />
        </TodayProvider>
      </AuthProvider>
    </SafeAreaProvider>,
  );
  await act(() => jest.advanceTimersByTimeAsync(500));
  return { ...fake, forget };
}

async function closeApp() {
  await screen.unmount();
}

test("after a restart with no signal, the saved route shows, marked offline", async () => {
  const { cache } = phone();
  await openApp(cache, [today(route())]); // 9:42, online
  await closeApp();

  await act(() => jest.advanceTimersByTimeAsync(30 * 60_000)); // 10:12, no signal
  const second = await openApp(cache, ["offline"]);
  expect(screen.getByTestId("stop-1")).toBeTruthy();
  expect(screen.getByTestId("offline")).toHaveTextContent(/Showing the route from 9:42 AM\.$/);
  expect(second.calls).toHaveLength(1);
});

test("after a restart the saved ETag is sent; a 304 keeps the route", async () => {
  const { cache } = phone();
  await openApp(cache, [today(route())]);
  await closeApp();

  const second = await openApp(cache, [304]);
  expect(second.calls[0].ifNoneMatch).toBe('"v1"');
  expect(screen.getByTestId("stop-3")).toBeTruthy();
  expect(screen.queryByTestId("withdrawn")).toBeNull();
});

test("a route withdrawn while the app was closed is reported", async () => {
  const { cache } = phone();
  await openApp(cache, [today(route())]);
  await closeApp();

  await openApp(cache, [today(null)]);
  expect(screen.getByTestId("withdrawn")).toHaveTextContent(/route DL-1DM-1002/);
  expect(screen.queryByTestId("stop-1")).toBeNull();
});

test("yesterday's saved route is never shown", async () => {
  const { cache, rows } = phone();
  await openApp(cache, [today(route())]);
  await closeApp();

  await act(() => jest.advanceTimersByTimeAsync(24 * 3600_000)); // the next morning, offline
  await openApp(cache, ["offline"]);
  expect(screen.queryByTestId("stop-1")).toBeNull();
  expect(screen.getByTestId("today-error")).toBeTruthy();
  expect(rows.rows.size).toBe(0); // deleted, not just hidden
});

test("left open past midnight: the old day's route goes at the next refresh", async () => {
  const { cache } = phone();
  await openApp(cache, [today(route()), "offline"]);
  expect(screen.getByTestId("stop-1")).toBeTruthy();

  await act(() => jest.advanceTimersByTimeAsync(24 * 3600_000));
  await act(async () => {
    for (const l of appStateListeners) l("active");
  });
  await act(() => jest.advanceTimersByTimeAsync(500));
  expect(screen.queryByTestId("stop-1")).toBeNull();
});

test("sign-out forgets the phone's copy", async () => {
  const { cache } = phone();
  const app = await openApp(cache, [today(route())]);
  await fireEvent.press(screen.getByTestId("logout"));
  expect(app.forget).toHaveBeenCalledTimes(1);
});

test("the default sign-out clears the device cache", async () => {
  // Without `forgetLocalData`, AuthProvider clears the real device cache (expo-sqlite).
  const { deviceTodayCache } = jest.requireActual("./deviceCache") as typeof import("./deviceCache");
  const clear = jest.spyOn(deviceTodayCache, "clear");
  const fake = fakeToday([today(route())]);
  await render(
    <AuthProvider tokens={tokens()} baseUrl="http://api.test" fetchImpl={fake.fetchImpl}>
      <TodayProvider cache={phone().cache}>
        <TodayScreen onOpenStop={jest.fn()} />
      </TodayProvider>
    </AuthProvider>,
  );
  await act(() => jest.advanceTimersByTimeAsync(500));
  await fireEvent.press(screen.getByTestId("logout"));
  expect(clear).toHaveBeenCalledTimes(1);
});

test("a fresh answer is saved for next time", async () => {
  const { cache } = phone();
  await openApp(cache, [today(route())]);
  expect((await cache.load(SESSION.user.id))?.body.route?.id).toBe("route-1");
});

test("the 10 s rule still holds with a saved route", async () => {
  const { cache } = phone();
  await openApp(cache, [today(route())]);
  await closeApp();
  const second = await openApp(cache, [304]);
  await act(async () => {
    for (const l of appStateListeners) l("active");
  });
  await act(() => jest.advanceTimersByTimeAsync(AUTO_REFRESH_MIN_GAP_MS - 1_000));
  expect(second.calls).toHaveLength(1);
});
