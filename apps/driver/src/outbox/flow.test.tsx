/**
 * #16 on the phone: Start route, Couldn't deliver, and what happens with no signal. The outbox
 * is real (memory store), the server is fake but remembers.
 */
import { act, fireEvent, screen, within } from "@testing-library/react-native";

import i18n from "../i18n";
import { FailedScreen } from "../screens/FailedScreen";
import { StopScreen } from "../screens/StopScreen";
import { TodayScreen } from "../screens/TodayScreen";
import { route } from "../today/fixtures";
import { AUTO_REFRESH_MIN_GAP_MS } from "../today/TodayProvider";
import { backInTheApp, fakeServer, newPhone, renderOnPhone, settle, useFakeApp } from "./testing";

/** An ISO time within a second of now (the test clock moves while screens settle). */
function aboutNow(iso: unknown): boolean {
  return typeof iso === "string" && Math.abs(Date.parse(iso) - Date.now()) < 1_000;
}

beforeEach(async () => {
  useFakeApp();
  await act(() => i18n.changeLanguage("en"));
});
afterEach(() => {
  jest.useRealTimers();
  jest.restoreAllMocks();
});

function started() {
  return fakeServer(route({ status: "in_progress", startedAt: "2026-11-22T03:00:00Z" }, 3));
}

// ------------------------------------------------------------------ Start route

test("Start route: on the road at once, sent with time and place, then confirmed", async () => {
  const server = fakeServer();
  const phone = await renderOnPhone(<TodayScreen onOpenStop={jest.fn()} />, server);
  await fireEvent.press(screen.getByTestId("start-route"));
  await settle();

  expect(screen.queryByTestId("start-route")).toBeNull();
  expect(screen.getByTestId("on-the-road")).toHaveTextContent("On the road");
  expect(phone.askLocation).toHaveBeenCalledTimes(1); // asked once, when starting the day
  const [w] = server.writes();
  expect(w.path).toBe("/v1/driver/routes/route-1/start");
  expect(w.body).toEqual({
    clientActionId: "00000000-0000-4000-8000-000000000001",
    startedAt: expect.any(String),
    location: { lat: 28.53, lng: 77.22 },
  });
  expect(aboutNow(w.body?.startedAt)).toBe(true);
  expect(phone.store.rows).toEqual([]); // the server has it

  await settle(AUTO_REFRESH_MIN_GAP_MS); // the refresh after sending (10 s rule)
  expect(screen.getByTestId("on-the-road")).toHaveTextContent(/^On the road$/);
  expect(server.state.calls.filter((c) => c.path === "/v1/driver/today")).toHaveLength(2);
});

test("Start route with no signal: saved, shown, sent when back online", async () => {
  const server = fakeServer();
  const phone = await renderOnPhone(<TodayScreen onOpenStop={jest.fn()} />, server);
  server.state.mode = "offline";
  await fireEvent.press(screen.getByTestId("start-route"));
  await settle();

  expect(screen.getByTestId("on-the-road")).toHaveTextContent("On the road · Waiting to send");
  expect(screen.getByTestId("unsent")).toHaveTextContent(/1 update waiting to send$/);
  expect(phone.store.rows).toHaveLength(1);

  server.state.mode = "online";
  await backInTheApp(); // or the network coming back
  expect(phone.store.rows).toEqual([]);
  expect(screen.queryByTestId("unsent")).toBeNull();
  const starts = server.writes().filter((c) => c.path.endsWith("/start"));
  expect(new Set(starts.map((c) => c.body?.clientActionId)).size).toBe(1); // one action, resent
});

test("sign-out is blocked while anything is unsent", async () => {
  const server = fakeServer();
  await renderOnPhone(<TodayScreen onOpenStop={jest.fn()} />, server);
  server.state.mode = "offline";
  await fireEvent.press(screen.getByTestId("start-route"));
  await settle();

  expect(screen.getByTestId("logout-blocked")).toHaveTextContent(
    "1 update not sent yet. Connect to the internet first.",
  );
  expect(screen.getByTestId("logout")).toBeDisabled();
  await fireEvent.press(screen.getByTestId("logout"));
  expect(server.state.calls.some((c) => c.path === "/v1/auth/logout")).toBe(false);

  server.state.mode = "online";
  await settle(5_000); // the first retry
  expect(screen.queryByTestId("logout-blocked")).toBeNull();
  expect(screen.getByTestId("logout")).toBeEnabled();
});

// ------------------------------------------------------------------ Couldn't deliver

test("the form needs a reason, and a note for “Other reason”", async () => {
  const server = started();
  const onDone = jest.fn();
  await renderOnPhone(<FailedScreen stopId="stop-2" onDone={onDone} />, server);

  await fireEvent.press(screen.getByTestId("failed-submit"));
  expect(screen.getByTestId("failed-problem")).toHaveTextContent("Choose a reason");
  await fireEvent.press(screen.getByTestId("reason-other"));
  await fireEvent.changeText(screen.getByTestId("failed-note"), "   ");
  await fireEvent.press(screen.getByTestId("failed-submit"));
  expect(screen.getByTestId("failed-problem")).toHaveTextContent(/^Write a short note/);
  expect(server.writes()).toEqual([]);
  expect(onDone).not.toHaveBeenCalled();
});

test("Couldn't deliver: saved and sent with the reason, note, time and place", async () => {
  const server = started();
  const onDone = jest.fn();
  await renderOnPhone(<FailedScreen stopId="stop-2" onDone={onDone} />, server);
  await fireEvent.press(screen.getByTestId("reason-other"));
  await fireEvent.changeText(screen.getByTestId("failed-note"), "  Gate locked  ");
  expect(screen.getByText("15 / 500")).toBeTruthy();
  await fireEvent.press(screen.getByTestId("failed-submit"));
  await settle();

  expect(onDone).toHaveBeenCalled();
  expect(server.writes()).toEqual([
    {
      method: "POST",
      path: "/v1/driver/stops/stop-2/complete",
      body: {
        clientActionId: "00000000-0000-4000-8000-000000000001",
        outcome: "failed",
        failureReason: "other",
        note: "Gate locked",
        capturedAt: expect.any(String),
        location: { lat: 28.53, lng: 77.22 },
      },
    },
  ]);
  expect(aboutNow(server.writes()[0].body?.capturedAt)).toBe(true);
});

test("no location: recorded anyway, without one", async () => {
  const server = started();
  await renderOnPhone(<FailedScreen stopId="stop-1" onDone={jest.fn()} />, server, {
    locate: async () => null,
  });
  await fireEvent.press(screen.getByTestId("reason-refused"));
  await fireEvent.press(screen.getByTestId("failed-submit"));
  await settle();
  expect(server.writes()[0].body).toMatchObject({ failureReason: "refused", note: null, location: null });
});

test("with no signal the stop shows failed and waiting, then goes", async () => {
  const server = started();
  const phone = newPhone();
  await renderOnPhone(<FailedScreen stopId="stop-2" onDone={jest.fn()} />, server, { phone });
  server.state.mode = "offline"; // signal lost at the door
  await fireEvent.press(screen.getByTestId("reason-address_not_found"));
  await fireEvent.press(screen.getByTestId("failed-submit"));
  await settle();
  await screen.unmount();

  // Back on the list (same phone: same outbox, same saved route), still offline.
  await renderOnPhone(<TodayScreen onOpenStop={jest.fn()} />, server, { phone });
  const row = screen.getByTestId("stop-2");
  expect(within(row).getByText("Failed")).toBeTruthy();
  expect(screen.getByTestId("sync-2")).toHaveTextContent(/Waiting to send$/);
  expect(screen.getByTestId("progress")).toHaveTextContent("1 of 3 done");
  expect(screen.getByTestId("unsent")).toHaveTextContent(/1 update waiting to send/);

  server.state.mode = "online";
  await backInTheApp();
  expect(phone.store.rows).toEqual([]);
  expect(screen.queryByTestId("sync-2")).toBeNull();
  await settle(AUTO_REFRESH_MIN_GAP_MS);
  expect(within(screen.getByTestId("stop-2")).getByText("Failed")).toBeTruthy(); // now from the server
});

async function failOnPhone(
  server: ReturnType<typeof fakeServer>,
  phone: ReturnType<typeof newPhone>,
  stopId: string,
  reason: string,
) {
  await renderOnPhone(<FailedScreen stopId={stopId} onDone={jest.fn()} />, server, { phone });
  await fireEvent.press(screen.getByTestId(`reason-${reason}`));
  await fireEvent.press(screen.getByTestId("failed-submit"));
  await settle();
  await screen.unmount();
}

test("refused by the server: explained, and only that stop is held up", async () => {
  const server = started();
  const phone = newPhone();
  // Stop 1 was already recorded as delivered by someone else; stop 3 is fine.
  server.state.refuseNext = {
    status: 409,
    code: "stop_already_completed",
    details: [{ loc: ["path", "stopId"], message: "x", type: "stop_already_completed", status: "delivered" }],
  };
  await failOnPhone(server, phone, "stop-1", "refused");
  await failOnPhone(server, phone, "stop-3", "customer_not_available");
  expect(server.state.route.stops[2].status).toBe("failed"); // stop 3 went through

  await renderOnPhone(<TodayScreen onOpenStop={jest.fn()} />, server, { phone });
  const [banner] = screen.getAllByTestId(/^attention-/);
  expect(banner).toHaveTextContent(/Stop 1: it was already recorded as delivered/);
  expect(screen.getByTestId("sync-1")).toHaveTextContent(/Not sent$/);
  expect(screen.getByTestId("logout")).toBeDisabled(); // not sent: can't sign out yet

  await fireEvent.press(screen.getAllByTestId(/^discard-/)[0]);
  await settle();
  expect(screen.queryAllByTestId(/^attention-/)).toEqual([]);
  expect(phone.store.rows).toEqual([]);
});

test("a server error on one stop: stuck with its reason and Try again; other stops still go", async () => {
  const server = started();
  const phone = newPhone();
  server.state.brokenStops.add("stop-1");
  await failOnPhone(server, phone, "stop-1", "refused");
  await failOnPhone(server, phone, "stop-3", "customer_not_available");
  expect(server.state.route.stops[2].status).toBe("failed"); // not held up by stop 1

  await renderOnPhone(<TodayScreen onOpenStop={jest.fn()} />, server, { phone });
  await settle(5_000 + 10_000); // retried with backoff: now stuck
  const [banner] = screen.getAllByTestId(/^attention-/);
  expect(banner).toHaveTextContent(/An update is stuck/);
  expect(banner).toHaveTextContent(/Stop 1: the server had a problem/);
  expect(banner).toHaveTextContent(/Tap Try again to send it now/);
  expect(within(banner).queryByTestId(/^discard-/)).toBeNull(); // a delivery isn't thrown away
  expect(screen.getByTestId("sync-1")).toHaveTextContent(/Not sent$/);
  expect(screen.queryByTestId("unsent")).toBeNull(); // not counted as just "waiting"

  server.state.brokenStops.clear();
  await fireEvent.press(within(banner).getByTestId(/^retry-/));
  await settle();
  expect(screen.queryAllByTestId(/^attention-/)).toEqual([]);
  expect(phone.store.rows).toEqual([]);
  expect(server.state.route.stops[0].status).toBe("failed");
});

test("an update left from an earlier route says so and doesn't hold up today's", async () => {
  const server = fakeServer(); // today's route, not started
  const phone = newPhone();
  await phone.store.add({
    id: "old-action", userId: "u2", kind: "complete_stop", routeId: "route-yesterday", stopId: "old-stop",
    body: { clientActionId: "old-action", outcome: "failed", failureReason: "refused" },
    photo: null, status: "queued", attempts: 0, nextAttemptAt: 0, error: null, serverStatus: null, createdAt: 0,
  });
  await renderOnPhone(<TodayScreen onOpenStop={jest.fn()} />, server, { phone });
  await settle();
  const [banner] = screen.getAllByTestId(/^attention-/);
  expect(banner).toHaveTextContent(/From an earlier route: it's no longer your stop/);

  await fireEvent.press(screen.getByTestId("start-route"));
  await settle();
  expect(server.state.route.status).toBe("in_progress"); // today's Start went through
  await fireEvent.press(within(banner).getByTestId(/^discard-/));
  await settle();
  expect(phone.store.rows).toEqual([]);
});

// ------------------------------------------------------------------ the stop screen

test("Couldn't deliver waits for the route to start", async () => {
  const server = fakeServer();
  const onFail = jest.fn();
  await renderOnPhone(<StopScreen stopId="stop-1" onBack={jest.fn()} onFail={onFail} />, server);
  expect(screen.getByTestId("couldnt-deliver")).toBeDisabled();
  expect(screen.getByTestId("start-first")).toHaveTextContent("Start the route first");
  await screen.unmount();

  await renderOnPhone(<StopScreen stopId="stop-1" onBack={jest.fn()} onFail={onFail} />, started());
  expect(screen.queryByTestId("start-first")).toBeNull();
  await fireEvent.press(screen.getByTestId("couldnt-deliver"));
  expect(onFail).toHaveBeenCalled();
});

test("a stop failed on this phone says why, and has no second Couldn't deliver", async () => {
  const server = started();
  const phone = newPhone();
  await renderOnPhone(<FailedScreen stopId="stop-1" onDone={jest.fn()} />, server, { phone });
  server.state.mode = "offline";
  await fireEvent.press(screen.getByTestId("reason-refused"));
  await fireEvent.press(screen.getByTestId("failed-submit"));
  await settle();
  await screen.unmount();

  await renderOnPhone(<StopScreen stopId="stop-1" onBack={jest.fn()} onFail={jest.fn()} />, server, { phone });
  expect(screen.getByTestId("failed-reason")).toHaveTextContent(
    "Recorded as failed: Customer refused · Waiting to send",
  );
  expect(screen.queryByTestId("couldnt-deliver")).toBeNull();
});

// ------------------------------------------------------------------ restart, idle, Hindi

test("after a restart, what was left is sent straight away", async () => {
  const server = started();
  const phone = newPhone();
  await renderOnPhone(<FailedScreen stopId="stop-1" onDone={jest.fn()} />, server, { phone });
  server.state.mode = "offline";
  await fireEvent.press(screen.getByTestId("reason-refused"));
  await fireEvent.press(screen.getByTestId("failed-submit"));
  await settle();
  await screen.unmount(); // the app is closed

  server.state.mode = "online";
  await renderOnPhone(<TodayScreen onOpenStop={jest.fn()} />, server, { phone });
  expect(phone.store.rows).toEqual([]);
  const sends = server.writes().filter((c) => c.path.endsWith("/complete"));
  expect(sends).toHaveLength(2); // the offline try, then this one
  expect(sends[0].body?.clientActionId).toBe(sends[1].body?.clientActionId);
});

test("idle with nothing to send: no requests at all", async () => {
  const server = started();
  await renderOnPhone(<TodayScreen onOpenStop={jest.fn()} />, server);
  await settle(60_000);
  expect(server.state.calls).toHaveLength(1); // the first /driver/today only
});

test("the reasons in Hindi", async () => {
  await act(() => i18n.changeLanguage("hi"));
  await renderOnPhone(<FailedScreen stopId="stop-1" onDone={jest.fn()} />, started());
  expect(screen.getByText("डिलीवरी क्यों नहीं हुई?")).toBeTruthy();
  expect(screen.getByTestId("reason-customer_not_available")).toHaveTextContent(/ग्राहक नहीं मिले$/);
  expect(screen.getByTestId("reason-other")).toHaveTextContent(/दूसरी वजह$/);
  await fireEvent.press(screen.getByTestId("failed-submit"));
  expect(screen.getByTestId("failed-problem")).toHaveTextContent("एक वजह चुनें");
});
