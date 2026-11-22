import { act, fireEvent, screen, waitFor, within } from "@testing-library/react-native";

import i18n from "../i18n";
import { route, today } from "../today/fixtures";
import { renderWithToday } from "../today/testing";
import { TodayScreen } from "./TodayScreen";

async function pullToRefresh() {
  const control = screen.getByTestId("today-list").props.refreshControl;
  await act(async () => {
    control.props.onRefresh();
  });
}

beforeEach(async () => {
  await act(() => i18n.changeLanguage("en"));
});

test("the route: summary, progress, stops in order, the next stop and cash to collect", async () => {
  const r = route({}, 3);
  r.stops[0].status = "delivered";
  await renderWithToday(<TodayScreen onOpenStop={jest.fn()} />, [today(r)]);

  const summary = screen.getByTestId("summary");
  expect(within(summary).getByText("Van DL-1DM-1002")).toBeTruthy();
  expect(within(summary).getByText("Mahindra Supro")).toBeTruthy();
  // The screen header says "Today's route"; the card doesn't repeat it.
  expect(within(summary).queryByText("Today's route")).toBeNull();
  expect(within(summary).getByText("From Okhla Hub · Start 9:00 AM")).toBeTruthy();
  expect(screen.getByTestId("progress")).toHaveTextContent("1 of 3 done");
  expect(screen.getByTestId("updated-at")).toHaveTextContent("Updated 9:42 AM");

  const order = screen.getAllByTestId(/^stop-\d+$/).map((el) => el.props.testID);
  expect(order).toEqual(["stop-1", "stop-2", "stop-3"]);
  const second = screen.getByTestId("stop-2");
  expect(within(second).getByText("Next")).toBeTruthy(); // stop 1 is done
  expect(within(second).getByText("ETA 9:40 AM")).toBeTruthy();
  expect(within(second).getByText("10:00 AM – 1:00 PM")).toBeTruthy();
  expect(within(screen.getByTestId("stop-1")).getByText("Delivered")).toBeTruthy();
  expect(within(screen.getByTestId("stop-1")).getByText("Near the metro station")).toBeTruthy();
  expect(screen.getByTestId("cod-1")).toHaveTextContent(/Collect ₹499$/);
  expect(screen.queryByTestId("cod-2")).toBeNull();
});

test("tapping a stop opens it", async () => {
  const onOpenStop = jest.fn();
  await renderWithToday(<TodayScreen onOpenStop={onOpenStop} />, [today(route())]);
  await fireEvent.press(screen.getByTestId("stop-3"));
  expect(onOpenStop).toHaveBeenCalledWith("stop-3");
});

test("no route yet: the empty state, and Check again asks the server", async () => {
  const fake = await renderWithToday(<TodayScreen onOpenStop={jest.fn()} />, [
    today(null),
    today(route()),
  ]);
  expect(screen.getByTestId("today-empty")).toHaveTextContent(/No route for today yet/);
  await fireEvent.press(screen.getByTestId("check-again"));
  await screen.findByTestId("stop-1");
  expect(fake.calls).toHaveLength(2);
});

test("pull to refresh sends the ETag; a 304 keeps the route", async () => {
  const fake = await renderWithToday(<TodayScreen onOpenStop={jest.fn()} />, [
    today(route()),
    304,
  ]);
  await pullToRefresh();
  await waitFor(() => expect(fake.calls).toHaveLength(2));
  expect(fake.calls[0].ifNoneMatch).toBeNull();
  expect(fake.calls[1].ifNoneMatch).toBe('"v1"');
  expect(screen.getByTestId("stop-3")).toBeTruthy();
  expect(screen.queryByTestId("offline")).toBeNull();
});

test("pull to refresh shows changes", async () => {
  const later = route();
  later.stops[0].status = "delivered";
  await renderWithToday(<TodayScreen onOpenStop={jest.fn()} />, [today(route()), today(later)]);
  expect(screen.getByTestId("progress")).toHaveTextContent("0 of 3 done");
  await pullToRefresh();
  await waitFor(() => expect(screen.getByTestId("progress")).toHaveTextContent("1 of 3 done"));
});

test("withdrawn: the route disappears and a warning says so until dismissed", async () => {
  await renderWithToday(<TodayScreen onOpenStop={jest.fn()} />, [
    today(route()),
    today(null),
    today(null),
  ]);
  expect(screen.queryByTestId("withdrawn")).toBeNull();
  await pullToRefresh();
  const banner = await screen.findByTestId("withdrawn");
  expect(banner).toHaveTextContent(/Your route was withdrawn/);
  expect(banner).toHaveTextContent(/route DL-1DM-1002/);
  expect(screen.queryByTestId("stop-1")).toBeNull();
  expect(screen.getByTestId("today-empty")).toBeTruthy();

  await pullToRefresh(); // still none: the warning stays
  expect(screen.getByTestId("withdrawn")).toBeTruthy();
  await fireEvent.press(screen.getByTestId("withdrawn-dismiss"));
  expect(screen.queryByTestId("withdrawn")).toBeNull();
});

test("withdrawn and replaced: a different route says it's new", async () => {
  const other = route({ id: "route-2", vehicle: { id: "van-5", registrationNumber: "DL-1DM-1005", vehicleType: null } }, 2);
  await renderWithToday(<TodayScreen onOpenStop={jest.fn()} />, [today(route()), today(other)]);
  await pullToRefresh();
  const banner = await screen.findByTestId("withdrawn");
  expect(banner).toHaveTextContent(/route DL-1DM-1002/);
  expect(banner).toHaveTextContent(/This is your new one/);
  expect(screen.getByTestId("progress")).toHaveTextContent("0 of 2 done");
});

test("offline refresh keeps the route and says how old it is", async () => {
  await renderWithToday(<TodayScreen onOpenStop={jest.fn()} />, [today(route()), "offline"]);
  await pullToRefresh();
  expect(await screen.findByTestId("offline")).toHaveTextContent(/Offline\. Showing the route from 9:42 AM\.$/);
  expect(screen.getByTestId("stop-1")).toBeTruthy();
});

test("offline on the first load: a message and Check again", async () => {
  await renderWithToday(<TodayScreen onOpenStop={jest.fn()} />, ["offline", today(route())]);
  expect(screen.getByTestId("today-error")).toHaveTextContent(/Can't reach RouteWise/);
  await fireEvent.press(screen.getByTestId("check-again"));
  await screen.findByTestId("stop-1");
});

test("in Hindi", async () => {
  await act(() => i18n.changeLanguage("hi"));
  await renderWithToday(<TodayScreen onOpenStop={jest.fn()} />, [today(route())]);
  expect(screen.getByTestId("progress")).toHaveTextContent("3 में से 0 पूरे");
  expect(screen.getByText("गाड़ी DL-1DM-1002")).toBeTruthy();
  expect(screen.getByTestId("cod-1")).toHaveTextContent(/₹499 लेने हैं$/);
});
