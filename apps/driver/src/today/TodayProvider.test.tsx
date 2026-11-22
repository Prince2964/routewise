/**
 * How often the app asks for today's route. A refresh changes state; nothing about that may
 * start another one. Requests come from: the first load, the driver pulling, the app coming
 * back to the foreground (at most once every 10 s, automatically), and nothing else.
 */
import { act, render, screen, waitFor } from "@testing-library/react-native";
import { AppState, type AppStateStatus } from "react-native";
import { SafeAreaProvider } from "react-native-safe-area-context";

import { AuthProvider } from "../auth/AuthProvider";
import type { Session, TokenStore } from "../auth/tokens";
import { TodayScreen } from "../screens/TodayScreen";
import { route, today } from "./fixtures";
import { fakeToday, NOW, SESSION, type Reply } from "./testing";
import { AUTO_REFRESH_MIN_GAP_MS, TodayProvider } from "./TodayProvider";

let appStateListeners: ((s: AppStateStatus) => void)[] = [];

beforeEach(() => {
  jest.useFakeTimers({ now: NOW });
  appStateListeners = [];
  jest.spyOn(AppState, "addEventListener").mockImplementation((type, listener) => {
    if (type === "change") appStateListeners.push(listener as (s: AppStateStatus) => void);
    return {
      remove: () => {
        appStateListeners = appStateListeners.filter((l) => l !== listener);
      },
    } as ReturnType<typeof AppState.addEventListener>;
  });
});

afterEach(() => {
  jest.useRealTimers();
  jest.restoreAllMocks();
});

function store(): TokenStore {
  let current: Session | null = SESSION;
  return {
    load: async () => current,
    save: async (s) => void (current = s),
    clear: async () => void (current = null),
  };
}

/** Like the app: TodayProvider with no `now` prop (the default clock). */
async function renderApp(replies: Reply[], delayMs = 0) {
  const fake = fakeToday(replies, delayMs);
  await render(
    <SafeAreaProvider
      initialMetrics={{
        frame: { x: 0, y: 0, width: 360, height: 760 },
        insets: { top: 0, left: 0, right: 0, bottom: 0 },
      }}
    >
      <AuthProvider tokens={store()} baseUrl="http://api.test" fetchImpl={fake.fetchImpl}>
        <TodayProvider>
          <TodayScreen onOpenStop={jest.fn()} />
        </TodayProvider>
      </AuthProvider>
    </SafeAreaProvider>,
  );
  await settle();
  return fake;
}

/** Let pending requests and renders finish (fake timers: advance a little at a time). */
async function settle(ms = 500) {
  await act(() => jest.advanceTimersByTimeAsync(ms));
}

async function idle(ms: number) {
  await act(() => jest.advanceTimersByTimeAsync(ms));
}

async function pull() {
  const control = screen.getByTestId("today-list").props.refreshControl;
  await act(async () => {
    control.props.onRefresh();
  });
}

async function appGoes(state: AppStateStatus) {
  await act(async () => {
    for (const l of appStateListeners) l(state);
  });
}

function spinning(): boolean {
  return screen.getByTestId("today-list").props.refreshControl.props.refreshing;
}

test("one request on start, then none while idle for 60 s", async () => {
  const fake = await renderApp([today(route())]);
  expect(screen.getByTestId("stop-1")).toBeTruthy();
  await idle(60_000);
  expect(fake.calls).toHaveLength(1);
});

test("idle with every kind of answer: 304s, a changed route, errors", async () => {
  for (const replies of [
    [today(route()), 304] as Reply[],
    [today(null)] as Reply[],
    ["offline"] as Reply[],
    [{ status: 500, code: "internal_error" }] as Reply[],
  ]) {
    const fake = await renderApp(replies);
    await idle(60_000);
    expect(fake.calls).toHaveLength(1);
    await screen.unmount();
  }
});

test("exactly one request per pull, every time", async () => {
  const fake = await renderApp([today(route()), 304]);
  for (let i = 1; i <= 3; i++) {
    await pull();
    await settle();
    expect(fake.calls).toHaveLength(1 + i);
  }
  await idle(60_000);
  expect(fake.calls).toHaveLength(4);
});

test("a pull while a request is in flight doesn't start a second one", async () => {
  const fake = await renderApp([today(route()), 304], 2_000);
  expect(fake.calls).toHaveLength(1);
  await idle(3_000); // the first answer arrives
  await pull();
  await pull();
  await pull();
  await settle(3_000);
  expect(fake.calls).toHaveLength(2);
});

test("exactly one request per return to the app, at most every 10 s", async () => {
  const fake = await renderApp([today(route()), 304]);
  await idle(AUTO_REFRESH_MIN_GAP_MS);

  await appGoes("background");
  await appGoes("active");
  await settle();
  expect(fake.calls).toHaveLength(2);

  // Straight back again (a notification shade, a quick app switch): too soon, no request.
  await appGoes("background");
  await appGoes("active");
  await settle();
  expect(fake.calls).toHaveLength(2);

  await idle(AUTO_REFRESH_MIN_GAP_MS);
  await appGoes("background");
  await appGoes("active");
  await settle();
  expect(fake.calls).toHaveLength(3);
  await idle(60_000);
  expect(fake.calls).toHaveLength(3);
});

test("a pull always refreshes, even right after an automatic one", async () => {
  const fake = await renderApp([today(route()), 304]);
  await pull(); // within 10 s of the first load
  await settle();
  expect(fake.calls).toHaveLength(2);
});

test.each([
  ["a 200", [today(route()), today(route({ status: "in_progress" }))]],
  ["a 304", [today(route()), 304]],
  ["an error", [today(route()), "offline"]],
  ["a server error", [today(route()), { status: 500, code: "internal_error" }]],
] as [string, Reply[]][])("the pull spinner stops after %s", async (_name, replies) => {
  await renderApp(replies, 1_000);
  await idle(2_000); // first load done
  expect(spinning()).toBe(false);
  await pull();
  expect(spinning()).toBe(true);
  await idle(2_000);
  await waitFor(() => expect(spinning()).toBe(false));
});

test("automatic refreshes don't show the pull spinner", async () => {
  await renderApp([today(route()), 304], 1_000);
  expect(spinning()).toBe(false); // first load: its own loading state
  await idle(AUTO_REFRESH_MIN_GAP_MS + 2_000);
  await appGoes("active");
  expect(spinning()).toBe(false);
});
