/**
 * #60 on the phone: the end-of-day summary and End route, with the real outbox and saved route
 * over a fake server that remembers.
 */
import { act, fireEvent, screen, within } from "@testing-library/react-native";
import type { DriverRoute } from "@routewise/shared";

import i18n from "../i18n";
import { useOutbox } from "../outbox/OutboxProvider";
import { backInTheApp, fakeServer, newPhone, renderOnPhone, settle, useFakeApp } from "../outbox/testing";
import { route } from "../today/fixtures";
import { AUTO_REFRESH_MIN_GAP_MS, useToday } from "../today/TodayProvider";
import { EndOfDayScreen } from "./EndOfDayScreen";
import { TodayScreen } from "./TodayScreen";

beforeEach(async () => {
  useFakeApp();
  await act(() => i18n.changeLanguage("en"));
});
afterEach(() => {
  jest.useRealTimers();
  jest.restoreAllMocks();
});

/** On the road: stop 1 delivered (₹450 of ₹499), stop 2 failed, stop 3 still to do. */
function onTheRoad(): DriverRoute {
  const r = route({ status: "in_progress", startedAt: "2026-11-22T03:00:00Z" }, 3);
  r.stops[0] = { ...r.stops[0], status: "delivered", codCollectedPaise: 45000 };
  r.stops[1] = { ...r.stops[1], status: "failed" };
  return r;
}

let grabbed: { outbox: ReturnType<typeof useOutbox>; today: ReturnType<typeof useToday> } | null = null;
function Grab() {
  grabbed = { outbox: useOutbox(), today: useToday() };
  return null;
}

test("the summary: counts, cash to hand in, and the amount that differs", async () => {
  await renderOnPhone(<EndOfDayScreen onBack={jest.fn()} />, fakeServer(onTheRoad()));
  expect(screen.getByTestId("count-delivered")).toHaveTextContent(/1\s*Delivered/);
  expect(screen.getByTestId("count-failed")).toHaveTextContent(/1\s*Couldn't deliver/);
  expect(screen.getByTestId("count-not-attempted")).toHaveTextContent(/1\s*Not attempted/);
  expect(screen.getByTestId("cash-total")).toHaveTextContent(/Cash to hand in\s*₹450$/);
  expect(screen.getByTestId("mismatch-1")).toHaveTextContent("Stop 1 · DEMO-S001: collected ₹450, due ₹499");
  expect(screen.getByTestId("end-route")).toBeEnabled();
});

test("End route stays disabled while updates are waiting to send, and says how many", async () => {
  const server = fakeServer(onTheRoad());
  await renderOnPhone(
    <>
      <EndOfDayScreen onBack={jest.fn()} />
      <Grab />
    </>,
    server,
  );
  server.state.mode = "offline";
  const r = grabbed!.today.data!.route!;
  await act(() => grabbed!.outbox.failStop(r, r.stops[2], "refused", null));
  await settle();

  expect(screen.getByTestId("end-blocked")).toHaveTextContent(
    "1 update is still waiting to send. You can end the route once it's sent.",
  );
  expect(screen.getByTestId("end-route")).toBeDisabled();
  await fireEvent.press(screen.getByTestId("end-route"));
  expect(server.writes().some((c) => c.path.endsWith("/complete") && c.path.includes("/routes/"))).toBe(false);

  server.state.mode = "online";
  await backInTheApp();
  expect(screen.queryByTestId("end-blocked")).toBeNull();
  expect(screen.getByTestId("end-route")).toBeEnabled();
});

test("End route with a stop left: confirmed first, then sent, and the customers leave the phone", async () => {
  const server = fakeServer(onTheRoad());
  const phone = newPhone();
  await renderOnPhone(<EndOfDayScreen onBack={jest.fn()} />, server, { phone });
  expect((await phone.cache.load("u2"))?.body.route?.stops[2].customerName).toBe("Customer 3");

  await fireEvent.press(screen.getByTestId("end-route"));
  expect(screen.getByTestId("end-confirm-text")).toHaveTextContent(
    "1 stop wasn't attempted. It goes back to your dispatcher to plan again. End the route?",
  );
  expect(server.writes()).toEqual([]); // nothing sent before the driver confirms
  await fireEvent.press(screen.getByTestId("end-confirm"));
  await settle();

  const [w] = server.writes();
  expect(w.path).toBe("/v1/driver/routes/route-1/complete");
  expect(w.body).toEqual({
    clientActionId: "00000000-0000-4000-8000-000000000001",
    completedAt: expect.any(String),
    location: { lat: 28.53, lng: 77.22 },
  });
  expect(screen.getByText("Route ended")).toBeTruthy();
  expect(screen.queryByTestId("end-route")).toBeNull();
  expect(screen.getByTestId("count-not-attempted")).toHaveTextContent(/1\s*Not attempted/);
  expect(screen.getByTestId("cash-total")).toHaveTextContent(/₹450$/); // the summary stays

  await settle(AUTO_REFRESH_MIN_GAP_MS); // the fresh answer after ending
  const saved = await phone.cache.load("u2");
  expect(saved?.body.route?.status).toBe("completed");
  expect(JSON.stringify(saved)).not.toMatch(/Customer \d|Saket|\+91900003|Ring twice/);
});

test("nothing left: End route needs no confirmation", async () => {
  const r = onTheRoad();
  r.stops[2] = { ...r.stops[2], status: "failed" };
  const server = fakeServer(r);
  await renderOnPhone(<EndOfDayScreen onBack={jest.fn()} />, server);
  await fireEvent.press(screen.getByTestId("end-route"));
  await settle();
  expect(screen.queryByTestId("end-confirm")).toBeNull();
  expect(server.writes().map((c) => c.path)).toEqual(["/v1/driver/routes/route-1/complete"]);
});

test("End route with no signal: shown ended and waiting, sent when back online", async () => {
  const server = fakeServer(onTheRoad());
  const phone = await renderOnPhone(<EndOfDayScreen onBack={jest.fn()} />, server);
  server.state.mode = "offline";
  await fireEvent.press(screen.getByTestId("end-route"));
  await fireEvent.press(screen.getByTestId("end-confirm"));
  await settle();

  expect(screen.getByText("Route ended")).toBeTruthy();
  expect(screen.getByTestId("end-waiting")).toBeTruthy();
  expect(phone.store.rows).toHaveLength(1);

  server.state.mode = "online";
  await backInTheApp();
  expect(phone.store.rows).toEqual([]);
  expect(screen.queryByTestId("end-waiting")).toBeNull();
  expect(server.state.route.status).toBe("completed");
});

test("Today: End of day while on the road; an ended route without addresses, and its summary", async () => {
  const server = fakeServer(onTheRoad());
  const onOpenSummary = jest.fn();
  await renderOnPhone(<TodayScreen onOpenStop={jest.fn()} onOpenSummary={onOpenSummary} />, server);
  expect(screen.getByTestId("open-summary")).toHaveTextContent(/End of day$/);
  await fireEvent.press(screen.getByTestId("open-summary"));
  expect(onOpenSummary).toHaveBeenCalled();

  server.state.route.status = "completed";
  server.state.route.stops = server.state.route.stops.map((s) => ({
    ...s,
    status: s.status === "pending" ? "not_attempted" : s.status,
    customerName: null,
    customerPhone: null,
    address: null,
    landmark: null,
    pincode: null,
    location: null,
    notes: null,
  }));
  server.state.version++;
  await backInTheApp();
  await settle(AUTO_REFRESH_MIN_GAP_MS);
  await backInTheApp();
  expect(screen.getByTestId("route-ended")).toHaveTextContent("Route ended");
  expect(screen.getByTestId("open-summary")).toHaveTextContent(/Day summary$/);
  const third = screen.getByTestId("stop-3");
  expect(within(third).getByText("DEMO-S003")).toBeTruthy();
  expect(within(third).getByText("Not attempted")).toBeTruthy();
  expect(within(third).queryByText(/Saket/)).toBeNull();
  expect(screen.getByTestId("progress")).toHaveTextContent("3 of 3 done");
});
