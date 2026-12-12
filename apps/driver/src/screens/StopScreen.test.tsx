import { act, fireEvent, screen } from "@testing-library/react-native";
import { Linking } from "react-native";

import i18n from "../i18n";
import { route, stop, today } from "../today/fixtures";
import { renderWithToday } from "../today/testing";
import { StopScreen } from "./StopScreen";

let openURL: jest.SpyInstance;

beforeEach(async () => {
  await act(() => i18n.changeLanguage("en"));
  openURL = jest.spyOn(Linking, "openURL").mockResolvedValue(undefined);
});

afterEach(() => openURL.mockRestore());

test("everything the driver needs at the door", async () => {
  await renderWithToday(<StopScreen stopId="stop-1" onBack={jest.fn()} />, [today(route())]);
  expect(screen.getByText("Stop 1 of 3")).toBeTruthy();
  expect(screen.getByText("Customer 1")).toBeTruthy();
  expect(screen.getByText("House 1, Saket, Delhi NCR, 110017")).toBeTruthy();
  expect(screen.getByText("Near the metro station")).toBeTruthy();
  expect(screen.getByText("10:00 AM – 1:00 PM")).toBeTruthy();
  expect(screen.getByText("9:20 AM")).toBeTruthy(); // ETA
  expect(screen.getByText("Ring twice")).toBeTruthy();
  expect(screen.getByTestId("cash")).toHaveTextContent(/₹499/);
  expect(screen.getByText("Order DEMO-S001")).toBeTruthy();
});

test("Navigate opens Google Maps at the pin; Call dials the customer", async () => {
  await renderWithToday(<StopScreen stopId="stop-1" onBack={jest.fn()} />, [today(route())]);
  await fireEvent.press(screen.getByTestId("navigate"));
  expect(openURL).toHaveBeenLastCalledWith(
    "https://www.google.com/maps/dir/?api=1&destination=28.521%2C77.21&travelmode=driving&dir_action=navigate",
  );
  await fireEvent.press(screen.getByTestId("call"));
  expect(openURL).toHaveBeenLastCalledWith("tel:+919000030001");
});

test("a prepaid stop has nothing to collect", async () => {
  await renderWithToday(<StopScreen stopId="stop-2" onBack={jest.fn()} />, [today(route())]);
  expect(screen.getByTestId("cash")).toHaveTextContent(/Nothing to collect/);
});

test("when Maps can't open, the driver is told", async () => {
  openURL.mockRejectedValueOnce(new Error("no app"));
  await renderWithToday(<StopScreen stopId="stop-1" onBack={jest.fn()} />, [today(route())]);
  await fireEvent.press(screen.getByTestId("navigate"));
  expect(await screen.findByTestId("stop-problem")).toHaveTextContent(/Couldn't open Google Maps/);
});

test("no phone number: no Call button", async () => {
  const r = route();
  r.stops[0] = stop(1, { customerPhone: null });
  await renderWithToday(<StopScreen stopId="stop-1" onBack={jest.fn()} />, [today(r)]);
  expect(screen.queryByTestId("call")).toBeNull();
  expect(screen.getByTestId("no-phone")).toBeTruthy();
});

test("a stop no longer on the route (withdrawn) says so and goes back", async () => {
  const onBack = jest.fn();
  await renderWithToday(<StopScreen stopId="stop-9" onBack={onBack} />, [today(route())]);
  expect(screen.getByTestId("stop-missing")).toHaveTextContent(/isn't on your route any more/);
  await fireEvent.press(screen.getByText("Back to the route"));
  expect(onBack).toHaveBeenCalled();
});

test("a visitor's demo stop (#146) shows its code, labelled as a demo; a real stop never does", async () => {
  const r = route({ demo: true, visitor: true });
  r.stops[0] = stop(1, { customerPhone: null, demoCode: "4242" });
  await renderWithToday(<StopScreen stopId="stop-1" onBack={jest.fn()} />, [today(r)]);
  expect(screen.getByText("4242 (in real use only the customer has this)")).toBeTruthy();
  await screen.unmount();

  await renderWithToday(<StopScreen stopId="stop-1" onBack={jest.fn()} />, [today(route())]);
  expect(screen.queryByText("Demo code")).toBeNull();
});
