/**
 * #16 Delivered on the phone: a photo, the cash and the customer's code, saved first, the photo
 * uploaded before the delivery is sent, and deleted from the phone once the server has it. The outbox is real
 * (memory store); the server and the object storage are fake but remember.
 */
import { act, fireEvent, screen, within } from "@testing-library/react-native";

import i18n from "../i18n";
import type { CaptureResult } from "../photos";
import { DeliveredScreen, parseRupees, rupeesInput } from "../screens/DeliveredScreen";
import { StopScreen } from "../screens/StopScreen";
import { TodayScreen } from "../screens/TodayScreen";
import { route, stop } from "../today/fixtures";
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
  opts: {
    phone?: ReturnType<typeof newPhone>;
    capture?: ReturnType<typeof camera>;
  } = {},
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

/** The customer reads out the code they got by SMS ("4242" on the fake server). */
async function enterCode(code = "4242") {
  await fireEvent.changeText(screen.getByTestId("code-input"), code);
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
  await enterCode();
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
    customerCode: "4242",
    location: { lat: 28.53, lng: 77.22 },
  });
  expect(server.codeCalls().map((c) => c.path)).toEqual(["/v1/driver/stops/stop-1/check-code"]);
  expect(server.state.route.stops[0].status).toBe("delivered");
  expect(server.photos.deleted).toEqual(["file:///data/pod/1.jpg"]);
  expect(server.photos.onPhone.size).toBe(0);
});

test("a prepaid stop asks for no cash", async () => {
  const server = started();
  await openDelivered(server, "stop-2");
  expect(screen.queryByTestId("cash-section")).toBeNull();
  await fireEvent.press(screen.getByTestId("take-photo"));
  await enterCode();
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
  await enterCode("4243"); // can't be checked now: saved as typed, the server checks it
  await fireEvent.press(screen.getByTestId("delivered-submit"));
  await settle();
  await screen.unmount();

  await renderOnPhone(<TodayScreen onOpenStop={jest.fn()} />, server, { phone });
  expect(within(screen.getByTestId("stop-2")).getByText("Delivered")).toBeTruthy();
  expect(screen.getByTestId("sync-2")).toHaveTextContent(/Waiting to send$/);
  expect(server.photos.onPhone.has("file:///data/pod/1.jpg")).toBe(true);
  expect(phone.store.rows[0].photo).toEqual({ uri: "file:///data/pod/1.jpg", key: null });
  expect(phone.store.rows[0].body).toMatchObject({ customerCode: "4243" });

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
  await fireEvent.press(screen.getByTestId("no-code"));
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

test("a wrong code can be fixed; three wrong ones lock it, then it's saved without", async () => {
  const server = started();
  const { onDone } = await openDelivered(server, "stop-2");
  await fireEvent.press(screen.getByTestId("take-photo"));

  await fireEvent.press(screen.getByTestId("delivered-submit"));
  expect(screen.getByTestId("delivered-problem")).toHaveTextContent('Enter the customer\'s code, or tap "Customer has no code"');
  await enterCode("12");
  await fireEvent.press(screen.getByTestId("delivered-submit"));
  expect(screen.getByTestId("delivered-problem")).toHaveTextContent("The code has 4 digits");
  expect(server.codeCalls()).toEqual([]);

  await enterCode("1111");
  await fireEvent.press(screen.getByTestId("delivered-submit"));
  expect(screen.getByTestId("delivered-problem")).toHaveTextContent("Code didn't match. 2 tries left.");
  await enterCode("2222");
  await fireEvent.press(screen.getByTestId("delivered-submit"));
  expect(screen.getByTestId("delivered-problem")).toHaveTextContent("Code didn't match. 1 try left.");
  await enterCode("3333");
  await fireEvent.press(screen.getByTestId("delivered-submit"));
  expect(screen.getByTestId("delivered-problem")).toHaveTextContent(/^Too many wrong codes/);
  expect(screen.getByTestId("code-input").props.editable).toBe(false);
  expect(onDone).not.toHaveBeenCalled();
  expect(server.writes()).toEqual([]);

  await fireEvent.press(screen.getByTestId("delivered-submit"));
  expect(onDone).toHaveBeenCalled();
  await settle();
  expect(server.writes()[1].body).toMatchObject({ outcome: "delivered", customerCode: null });
  expect(server.codeCalls()).toHaveLength(3);
});

test("a wrong code fixed on the second try is saved", async () => {
  const server = started();
  await openDelivered(server, "stop-2");
  await fireEvent.press(screen.getByTestId("take-photo"));
  await enterCode("4243");
  await fireEvent.press(screen.getByTestId("delivered-submit"));
  expect(screen.getByTestId("delivered-problem")).toHaveTextContent("Code didn't match. 2 tries left.");
  await enterCode("4242");
  await fireEvent.press(screen.getByTestId("delivered-submit"));
  await settle();
  expect(server.writes()[1].body).toMatchObject({ customerCode: "4242" });
});

test("the customer has no code: saved without one, and dispatch is told", async () => {
  const server = started();
  await openDelivered(server, "stop-2");
  await fireEvent.press(screen.getByTestId("take-photo"));
  await fireEvent.press(screen.getByTestId("no-code"));
  expect(screen.getByTestId("code-skipped")).toHaveTextContent("Dispatch will see this delivery as not verified.");
  expect(screen.queryByTestId("code-input")).toBeNull();
  await fireEvent.press(screen.getByTestId("delivered-submit"));
  await settle();
  expect(server.writes()[1].body).toMatchObject({ outcome: "delivered", customerCode: null });
  expect(server.codeCalls()).toEqual([]);
});

test("send the code again: the new one works, the old one doesn't", async () => {
  const server = started();
  await openDelivered(server, "stop-2");
  await fireEvent.press(screen.getByTestId("take-photo"));
  await fireEvent.press(screen.getByTestId("resend-code"));
  expect(screen.getByTestId("code-note")).toHaveTextContent(/^A new code was sent to the customer. The old one no longer works.$/);
  expect(server.codeCalls().map((c) => c.path)).toEqual(["/v1/driver/stops/stop-2/customer-code"]);

  await enterCode("4242");
  await fireEvent.press(screen.getByTestId("delivered-submit"));
  expect(screen.getByTestId("delivered-problem")).toHaveTextContent("Code didn't match. 2 tries left.");
  await enterCode("5002");
  await fireEvent.press(screen.getByTestId("delivered-submit"));
  await settle();
  expect(server.writes()[1].body).toMatchObject({ customerCode: "5002" });
});

test("send the code again: too soon, too often, or no signal says why", async () => {
  const server = started();
  await openDelivered(server, "stop-2");
  server.state.refuseNext = { status: 429, code: "code_sent_recently" };
  await fireEvent.press(screen.getByTestId("resend-code"));
  expect(screen.getByTestId("delivered-problem")).toHaveTextContent("The code was sent a moment ago. Try again in 60 s.");
  server.state.refuseNext = { status: 429, code: "too_many_codes" };
  await fireEvent.press(screen.getByTestId("resend-code"));
  expect(screen.getByTestId("delivered-problem")).toHaveTextContent("The code was already sent 3 times.");
  server.state.mode = "offline";
  await fireEvent.press(screen.getByTestId("resend-code"));
  expect(screen.getByTestId("delivered-problem")).toHaveTextContent("Couldn't send the code. Check your signal and try again.");
});

test("a customer with no phone got no code, so none is asked for", async () => {
  const server = fakeServer(
    route({ status: "in_progress", startedAt: "2026-11-22T03:00:00Z", stops: [1, 2, 3].map((n) => stop(n, { customerPhone: null })) }),
  );
  await openDelivered(server, "stop-2");
  expect(screen.queryByTestId("code-section")).toBeNull();
  await fireEvent.press(screen.getByTestId("take-photo"));
  await fireEvent.press(screen.getByTestId("delivered-submit"));
  await settle();
  expect(server.writes()[1].body).toMatchObject({ outcome: "delivered", customerCode: null });
});

test("no code was sent (route started before codes): nothing asked, and a code can be sent now", async () => {
  const server = fakeServer(
    route({ status: "in_progress", startedAt: "2026-11-22T03:00:00Z", stops: [1, 2, 3].map((n) => stop(n, { codeSent: false })) }),
  );
  await openDelivered(server, "stop-2");
  expect(screen.queryByTestId("code-section")).toBeNull();
  expect(screen.getByTestId("no-code-sent")).toHaveTextContent(/No delivery code was sent to this customer/);
  await fireEvent.press(screen.getByTestId("take-photo"));
  await fireEvent.press(screen.getByTestId("delivered-submit"));
  await settle();
  expect(server.writes()[1].body).toMatchObject({ outcome: "delivered", customerCode: null });
  expect(server.codeCalls()).toEqual([]);
});

test("no code was sent: the driver sends one, then it's asked for", async () => {
  const server = fakeServer(
    route({ status: "in_progress", startedAt: "2026-11-22T03:00:00Z", stops: [1, 2, 3].map((n) => stop(n, { codeSent: false })) }),
  );
  await openDelivered(server, "stop-2");
  await fireEvent.press(screen.getByTestId("send-code"));
  expect(screen.queryByTestId("no-code-sent")).toBeNull();
  expect(screen.getByTestId("code-note")).toHaveTextContent("A code was sent to the customer. Ask them for it.");
  await fireEvent.press(screen.getByTestId("take-photo"));
  await enterCode("5002");
  await fireEvent.press(screen.getByTestId("delivered-submit"));
  await settle();
  expect(server.writes()[1].body).toMatchObject({ customerCode: "5002" });
});

test("the code screen reads in Hindi", async () => {
  const server = started();
  await openDelivered(server, "stop-2");
  await act(() => i18n.changeLanguage("hi"));
  expect(screen.getByTestId("code-section")).toHaveTextContent(/ग्राहक का डिलीवरी कोड/);
  expect(screen.getByTestId("no-code")).toHaveTextContent("ग्राहक के पास कोड नहीं है");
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

test("a visitor's demo route (#146): the code is shown, the photo stays on the phone, no location", async () => {
  const server = fakeServer(
    route(
      {
        status: "in_progress",
        startedAt: "2026-11-22T03:00:00Z",
        demo: true,
        visitor: true,
      },
      3,
    ),
  );
  for (const s of server.state.route.stops)
    Object.assign(s, { customerPhone: null, demoCode: "4242" });
  const { onDone } = await openDelivered(server, "stop-1");
  expect(screen.getByTestId("demo-code")).toHaveTextContent(/^Demo code: 4242/);
  expect(screen.getByTestId("demo-code")).toHaveTextContent(
    /In real use only the customer has this/,
  );
  expect(screen.queryByTestId("resend-code")).toBeNull(); // nobody to text

  await fireEvent.press(screen.getByTestId("take-photo"));
  await enterCode("4242");
  await fireEvent.press(screen.getByTestId("delivered-submit"));
  expect(onDone).toHaveBeenCalled();
  await settle();

  const writes = server.writes();
  expect(writes.map((w) => w.path)).toEqual(["/v1/driver/stops/stop-1/complete"]);
  expect(writes[0].body).toMatchObject({
    outcome: "delivered",
    customerCode: "4242",
    location: null,
  });
  expect(writes[0].body).not.toHaveProperty("photoKey");
  expect(server.photos.upload).not.toHaveBeenCalled();
  expect(server.photos.onPhone.size).toBe(0); // deleted at once: never needed
  expect(server.state.route.stops[0].status).toBe("delivered");
});
