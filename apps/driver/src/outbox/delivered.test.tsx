/**
 * #16 Delivered on the phone: a photo and the cash, saved first, the photo uploaded before the
 * delivery is sent, and deleted from the phone once the server has it. The outbox is real
 * (memory store); the server and the object storage are fake but remember.
 */
import { act, fireEvent, screen, within } from "@testing-library/react-native";

import i18n from "../i18n";
import type { CaptureResult } from "../photos";
import { DeliveredScreen, parseRupees, rupeesInput } from "../screens/DeliveredScreen";
import { StopScreen } from "../screens/StopScreen";
import { TodayScreen } from "../screens/TodayScreen";
import { route } from "../today/fixtures";
import { backInTheApp, fakeServer, newPhone, renderOnPhone, settle, useFakeApp } from "./testing";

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

/** A camera that "takes" photos into the fake phone's storage. */
function camera(server: ReturnType<typeof fakeServer>, results: CaptureResult["kind"][] = []) {
  let n = 0;
  return jest.fn(async (): Promise<CaptureResult> => {
    const kind = results.shift() ?? "ok";
    if (kind !== "ok") return { kind } as CaptureResult;
    const uri = `file:///data/pod/${++n}.jpg`;
    server.photos.onPhone.add(uri);
    return { kind: "ok", uri };
  });
}

async function openDelivered(
  server: ReturnType<typeof fakeServer>,
  stopId: string,
  opts: { phone?: ReturnType<typeof newPhone>; capture?: ReturnType<typeof camera> } = {},
) {
  const onDone = jest.fn();
  const capture = opts.capture ?? camera(server);
  const discardPhoto = jest.fn((uri: string) => server.photos.remove(uri));
  await renderOnPhone(
    <DeliveredScreen stopId={stopId} onDone={onDone} capture={capture} discardPhoto={discardPhoto} />,
    server,
    { phone: opts.phone },
  );
  return { onDone, capture, discardPhoto };
}

test("rupees in the cash field", () => {
  expect(parseRupees("499")).toBe(49900);
  expect(parseRupees(" ₹1,250.5 ")).toBe(125050);
  expect(parseRupees("1250.05")).toBe(125005);
  for (const bad of ["", "abc", "1.234", "-5", "12345678"]) expect(parseRupees(bad)).toBeNull();
  expect(rupeesInput(49900)).toBe("499");
  expect(rupeesInput(125050)).toBe("1250.50");
});

test("a photo is needed, and the cash (prefilled with what's due) must be an amount", async () => {
  const server = started();
  const { onDone } = await openDelivered(server, "stop-1"); // ₹499 to collect
  expect(screen.getByTestId("cash-section")).toHaveTextContent(/Due: ₹499/);
  expect(screen.getByTestId("cash-input").props.value).toBe("499");

  await fireEvent.press(screen.getByTestId("delivered-submit"));
  expect(screen.getByTestId("delivered-problem")).toHaveTextContent("Take a photo of the delivery first");

  await fireEvent.press(screen.getByTestId("take-photo"));
  expect(screen.getByTestId("delivered-photo")).toBeTruthy();
  await fireEvent.changeText(screen.getByTestId("cash-input"), "4,5o");
  await fireEvent.press(screen.getByTestId("delivered-submit"));
  expect(screen.getByTestId("delivered-problem")).toHaveTextContent("Enter an amount like 499 or 499.50");
  await fireEvent.changeText(screen.getByTestId("cash-input"), "");
  await fireEvent.press(screen.getByTestId("delivered-submit"));
  expect(screen.getByTestId("delivered-problem")).toHaveTextContent("Enter the cash you collected");
  expect(onDone).not.toHaveBeenCalled();
  expect(server.writes()).toEqual([]);
});

test("Delivered: the photo goes to storage first, then the delivery naming it; then it's deleted", async () => {
  const server = started();
  const { onDone } = await openDelivered(server, "stop-1");
  await fireEvent.press(screen.getByTestId("take-photo"));
  await fireEvent.changeText(screen.getByTestId("cash-input"), "450");
  expect(screen.getByTestId("cash-differs")).toHaveTextContent(/^That's not the ₹499 due./);
  await fireEvent.press(screen.getByTestId("delivered-submit"));
  expect(onDone).toHaveBeenCalled();
  await settle();

  const writes = server.writes();
  expect(writes.map((w) => w.path)).toEqual([
    "/v1/driver/stops/stop-1/photo-upload",
    "/v1/driver/stops/stop-1/complete",
  ]);
  expect(server.photos.upload).toHaveBeenCalledWith("file:///data/pod/1.jpg", expect.objectContaining({ key: "pod/org/stop-1/1.jpg" }));
  expect(writes[1].body).toMatchObject({
    outcome: "delivered",
    photoKey: "pod/org/stop-1/1.jpg",
    codCollectedPaise: 45000,
    location: { lat: 28.53, lng: 77.22 },
  });
  expect(server.state.route.stops[0].status).toBe("delivered");
  expect(server.photos.deleted).toEqual(["file:///data/pod/1.jpg"]);
  expect(server.photos.onPhone.size).toBe(0);
});

test("a prepaid stop asks for no cash", async () => {
  const server = started();
  await openDelivered(server, "stop-2");
  expect(screen.queryByTestId("cash-section")).toBeNull();
  await fireEvent.press(screen.getByTestId("take-photo"));
  await fireEvent.press(screen.getByTestId("delivered-submit"));
  await settle();
  expect(server.writes()[1].body).toMatchObject({ outcome: "delivered", codCollectedPaise: null });
});

test("with no signal: delivered and waiting on the list, the photo kept until it's sent", async () => {
  const server = started();
  const phone = newPhone();
  await openDelivered(server, "stop-2", { phone });
  server.state.mode = "offline";
  await fireEvent.press(screen.getByTestId("take-photo"));
  await fireEvent.press(screen.getByTestId("delivered-submit"));
  await settle();
  await screen.unmount();

  await renderOnPhone(<TodayScreen onOpenStop={jest.fn()} />, server, { phone });
  expect(within(screen.getByTestId("stop-2")).getByText("Delivered")).toBeTruthy();
  expect(screen.getByTestId("sync-2")).toHaveTextContent(/Waiting to send$/);
  expect(server.photos.onPhone.has("file:///data/pod/1.jpg")).toBe(true);
  expect(phone.store.rows[0].photo).toEqual({ uri: "file:///data/pod/1.jpg", key: null });

  server.state.mode = "online";
  await backInTheApp();
  expect(phone.store.rows).toEqual([]);
  expect(server.state.route.stops[1].status).toBe("delivered");
  expect(server.photos.onPhone.size).toBe(0);
});

test("uploaded but not completed (signal lost in between): the retry doesn't upload again", async () => {
  const server = started();
  const phone = newPhone();
  await openDelivered(server, "stop-2", { phone });
  await fireEvent.press(screen.getByTestId("take-photo"));
  server.state.refuseNext = { status: 503, code: "unavailable" }; // the complete, after the upload
  // The upload link request is a POST too: let it through, refuse the next one.
  const realFetch = server.fetchImpl as jest.Mock;
  const impl = realFetch.getMockImplementation()!;
  let posts = 0;
  realFetch.mockImplementation(async (url: string, init?: RequestInit) => {
    if (init?.method === "POST" && String(url).includes("/v1/driver/") && ++posts === 1) {
      const saved = server.state.refuseNext;
      server.state.refuseNext = null;
      const res = await impl(url, init);
      server.state.refuseNext = saved;
      return res;
    }
    return impl(url, init);
  });
  await fireEvent.press(screen.getByTestId("delivered-submit"));
  await settle();
  expect(server.photos.upload).toHaveBeenCalledTimes(1);
  expect(phone.store.rows[0].photo?.key).toBe("pod/org/stop-2/1.jpg");

  await settle(10_000); // the backoff
  expect(server.photos.upload).toHaveBeenCalledTimes(1);
  expect(server.state.route.stops[1].status).toBe("delivered");
  expect(phone.store.rows).toEqual([]);
});

test("a retake replaces the photo, and leaving without saving deletes it", async () => {
  const server = started();
  const { discardPhoto } = await openDelivered(server, "stop-2");
  await fireEvent.press(screen.getByTestId("take-photo"));
  await fireEvent.press(screen.getByTestId("take-photo"));
  expect(discardPhoto).toHaveBeenCalledWith("file:///data/pod/1.jpg");
  await screen.unmount();
  expect(discardPhoto).toHaveBeenCalledWith("file:///data/pod/2.jpg");
  expect(server.photos.onPhone.size).toBe(0);
  expect(server.writes()).toEqual([]);
});

test("camera refused: says why and offers Settings; cancelling changes nothing", async () => {
  const server = started();
  await openDelivered(server, "stop-2", { capture: camera(server, ["cancelled", "denied"]) });
  await fireEvent.press(screen.getByTestId("take-photo"));
  expect(screen.queryByTestId("delivered-problem")).toBeNull();
  await fireEvent.press(screen.getByTestId("take-photo"));
  expect(screen.getByTestId("delivered-problem")).toHaveTextContent(/needs the camera/);
  expect(screen.getByTestId("open-settings")).toBeTruthy();
});

test("the stop screen offers Delivered once the route has started", async () => {
  const server = started();
  const onDeliver = jest.fn();
  await renderOnPhone(<StopScreen stopId="stop-2" onBack={jest.fn()} onFail={jest.fn()} onDeliver={onDeliver} />, server);
  await fireEvent.press(screen.getByTestId("delivered"));
  expect(onDeliver).toHaveBeenCalled();
  await screen.unmount();

  const planned = fakeServer(route({}, 3));
  await renderOnPhone(<StopScreen stopId="stop-2" onBack={jest.fn()} onFail={jest.fn()} onDeliver={onDeliver} />, planned);
  expect(screen.getByTestId("delivered")).toBeDisabled();
});
