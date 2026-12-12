/**
 * #17 on the phone: location sharing follows the route. Start route turns it on (even with no
 * signal), opening the app turns it back on, the end of the route and signing out turn it off,
 * and a phone that can't share its location says so. Real Auth, Today and Outbox providers
 * over the fake server; a real Tracker over a fake location service.
 */
import { act, fireEvent, screen } from "@testing-library/react-native";

import i18n from "../i18n";
import { backInTheApp, fakeServer, renderOnPhone, settle, toTheBackground, useFakeApp } from "../outbox/testing";
import { TodayScreen } from "../screens/TodayScreen";
import { route } from "../today/fixtures";
import { AUTO_REFRESH_MIN_GAP_MS } from "../today/TodayProvider";
import { memoryPingBuffer } from "./buffer";
import { SEND_EVERY_MS, Tracker } from "./tracker";

beforeEach(async () => {
  useFakeApp();
  await act(() => i18n.changeLanguage("en"));
});
afterEach(() => {
  jest.useRealTimers();
  jest.restoreAllMocks();
});

function phoneTracker() {
  type Fake = { started: boolean; fail: Error | null } & Record<string, unknown>;
  const location: Fake & {
    intervals?: number[];
    start: jest.Mock;
    stop: jest.Mock;
    isStarted: jest.Mock;
  } = {
    started: false,
    fail: null as Error | null,
    start: jest.fn(async () => {
      if (location.fail) throw location.fail;
      location.started = true;
    }),
    stop: jest.fn(async () => void (location.started = false)),
    isStarted: jest.fn(async () => location.started),
  };
  const buffer = memoryPingBuffer();
  const tracker = new Tracker({
    buffer,
    location,
    battery: async () => 0.8,
    allowNotifications: async () => undefined,
    uuid: () => "install-1",
    now: () => Date.now(),
  });
  return { tracker, location, buffer };
}

const pings = (server: ReturnType<typeof fakeServer>) =>
  server.state.calls.filter((c) => c.path === "/v1/tracking/pings");

test("Start route turns location sharing on; nothing before it", async () => {
  const server = fakeServer();
  const phone = phoneTracker();
  await renderOnPhone(<TodayScreen onOpenStop={jest.fn()} />, server, { tracker: phone.tracker });
  expect(phone.location.start).not.toHaveBeenCalled();

  await fireEvent.press(screen.getByTestId("start-route"));
  await settle();
  expect(phone.location.started).toBe(true);
  expect(JSON.parse((await phone.buffer.getState("active"))!)).toEqual({ userId: "u2", routeId: "route-1" });
});

test("Start route with no signal still turns it on; pings wait and go when back online", async () => {
  const server = fakeServer();
  const phone = phoneTracker();
  await renderOnPhone(<TodayScreen onOpenStop={jest.fn()} />, server, { tracker: phone.tracker });
  server.state.mode = "offline"; // the signal goes before the driver taps Start
  await fireEvent.press(screen.getByTestId("start-route"));
  await settle();
  expect(phone.location.started).toBe(true);

  await act(() => phone.tracker.onLocations([{ timestamp: Date.now(), coords: { latitude: 28.5, longitude: 77.2, accuracy: 9, speed: 5, heading: 10 } }]));
  await settle(SEND_EVERY_MS);
  expect(phone.buffer.rows).toHaveLength(1); // couldn't go

  server.state.mode = "online";
  await settle(SEND_EVERY_MS); // the app sends every 10 s while it's open
  const sent = pings(server).filter((c) => (c.body?.pings as unknown[] | undefined)?.length);
  expect(sent.at(-1)?.body).toMatchObject({ deviceId: "app-install-1", routeId: "route-1" });
  expect(phone.buffer.rows).toHaveLength(0);
});

test("a route already in progress is shared again when the app opens, and when it comes back", async () => {
  const server = fakeServer(route({ status: "in_progress", startedAt: "2026-11-22T03:00:00Z" }, 3));
  const phone = phoneTracker();
  await renderOnPhone(<TodayScreen onOpenStop={jest.fn()} />, server, { tracker: phone.tracker });
  expect(phone.location.start).toHaveBeenCalledTimes(1);

  await toTheBackground();
  phone.location.started = false; // Android stopped the service while the app was away
  expect(phone.location.start).toHaveBeenCalledTimes(1); // never started from the background
  await backInTheApp();
  expect(phone.location.start).toHaveBeenCalledTimes(2);
});

test("the end of the route turns it off", async () => {
  const server = fakeServer(route({ status: "in_progress", startedAt: "2026-11-22T03:00:00Z" }, 3));
  const phone = phoneTracker();
  await renderOnPhone(<TodayScreen onOpenStop={jest.fn()} />, server, { tracker: phone.tracker });
  expect(phone.location.started).toBe(true);

  server.state.route.status = "completed";
  server.state.version++;
  await settle(AUTO_REFRESH_MIN_GAP_MS);
  await backInTheApp();
  expect(phone.location.stop).toHaveBeenCalled();
  expect(phone.location.started).toBe(false);
  expect(await phone.buffer.getState("active")).toBeNull();
});

test("signing out turns it off", async () => {
  const server = fakeServer(route({ status: "in_progress", startedAt: "2026-11-22T03:00:00Z" }, 3));
  const phone = phoneTracker();
  await renderOnPhone(<TodayScreen onOpenStop={jest.fn()} />, server, { tracker: phone.tracker });
  expect(phone.location.started).toBe(true);
  await act(async () => screen.unmount());
  await settle();
  expect(phone.location.started).toBe(false);
});

test("no location permission: the driver is told, with a way to Settings", async () => {
  const server = fakeServer(route({ status: "in_progress", startedAt: "2026-11-22T03:00:00Z" }, 3));
  const phone = phoneTracker();
  phone.location.fail = new Error("Not authorized to use location services");
  await renderOnPhone(<TodayScreen onOpenStop={jest.fn()} />, server, { tracker: phone.tracker });
  expect(screen.getByTestId("location-off")).toHaveTextContent(/Your location isn't being shared/);
  expect(screen.getByTestId("location-settings")).toBeTruthy();

  // Allowed in Settings, back in the app: the warning goes.
  phone.location.fail = null;
  await backInTheApp();
  expect(screen.queryByTestId("location-off")).toBeNull();
  expect(phone.location.started).toBe(true);
});

test("a build without the location modules: the route still starts, and the driver is asked to update", async () => {
  const server = fakeServer();
  await renderOnPhone(<TodayScreen onOpenStop={jest.fn()} />, server, { tracker: null });
  expect(screen.queryByTestId("location-update")).toBeNull(); // nothing to share before Start

  await fireEvent.press(screen.getByTestId("start-route"));
  await settle();
  expect(server.state.calls.some((c) => c.path === "/v1/driver/routes/route-1/start")).toBe(true);
  expect(screen.getByTestId("location-update")).toHaveTextContent(/Update the app to share location/);
  expect(screen.queryByTestId("location-off")).toBeNull(); // Settings can't fix this
  expect(screen.queryByTestId("location-settings")).toBeNull();
  expect(pings(server)).toHaveLength(0);
});

test("a demo route (#146) never shares location, nor asks for it, and says it's a demo", async () => {
  const server = fakeServer(route({ demo: true, visitor: true }));
  const phone = phoneTracker();
  const { askLocation } = await renderOnPhone(<TodayScreen onOpenStop={jest.fn()} />, server, {
    tracker: phone.tracker,
  });
  expect(screen.getByTestId("demo-strip")).toHaveTextContent(
    /^Demo route: the customers are invented/,
  );
  await fireEvent.press(screen.getByTestId("start-route"));
  await settle(SEND_EVERY_MS);
  expect(server.state.route.status).toBe("in_progress");
  expect(phone.location.start).not.toHaveBeenCalled();
  expect(askLocation).not.toHaveBeenCalled();
  const start = server.state.calls.find((c) => c.path === "/v1/driver/routes/route-1/start");
  expect(start?.body).toMatchObject({ location: null });
  expect(pings(server)).toEqual([]);
});
