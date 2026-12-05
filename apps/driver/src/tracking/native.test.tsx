/**
 * An app built before #95 has no expo-task-manager or expo-battery. Loading them there threw
 * at startup and the app crashed; now it checks first (`trackingSupported`).
 */
import { TRACKING_MODULES, trackingSupported } from "./native";

const missing = (name: string) => () => {
  throw new Error(`Cannot find native module '${name}'`);
};

afterEach(() => {
  jest.resetModules();
  jest.dontMock("./native");
  jest.dontMock("./device");
  jest.dontMock("expo-task-manager");
});

test("supported only when every module is in the build", () => {
  expect(trackingSupported(() => ({}))).toBe(true);
  for (const gone of TRACKING_MODULES) {
    expect(trackingSupported((m) => (m === gone ? null : {}))).toBe(false);
  }
});

test("without the modules, the startup task file loads nothing native and defines no task", () => {
  jest.doMock("./native", () => ({ trackingSupported: () => false }));
  jest.doMock("expo-task-manager", missing("ExpoTaskManager"));
  jest.doMock("./device", missing("ExpoBattery"));
  expect(() => jest.isolateModules(() => require("./task"))).not.toThrow();
});

test("with the modules, the task is defined", () => {
  const defineTask = jest.fn();
  jest.doMock("./native", () => ({ trackingSupported: () => true }));
  jest.doMock("expo-task-manager", () => ({ defineTask }));
  jest.doMock("./device", () => ({ LOCATION_TASK: "routewise-live-location", tracker: {} }));
  jest.isolateModules(() => require("./task"));
  expect(defineTask).toHaveBeenCalledWith("routewise-live-location", expect.any(Function));
});

test("without the modules, the provider renders and never loads the device tracker", async () => {
  jest.doMock("./native", () => ({ trackingSupported: () => false }));
  jest.doMock("./device", missing("ExpoBattery"));
  // Only the provider's own default is under test: stub what it reads from the other providers.
  jest.doMock("../auth/AuthProvider", () => ({ useAuth: () => ({ api: {}, state: { status: "signedOut" } }) }));
  jest.doMock("../today/TodayProvider", () => ({ useToday: () => ({ loading: false }) }));
  jest.doMock("../outbox/OutboxProvider", () => ({ useRouteView: () => ({ route: null }) }));
  // React, the renderer and the provider from one module registry (one copy of React).
  let shown!: Promise<string>;
  jest.isolateModules(() => {
    /* eslint-disable @typescript-eslint/no-require-imports */
    const { createElement } = require("react") as typeof import("react");
    const { Text } = require("react-native") as typeof import("react-native");
    // `pure`: no afterEach registered on import (not allowed inside a test).
    const rntl = require("@testing-library/react-native/pure") as typeof import("@testing-library/react-native");
    const { TrackingProvider } = require("./TrackingProvider") as typeof import("./TrackingProvider");
    /* eslint-enable @typescript-eslint/no-require-imports */
    shown = rntl
      .render(createElement(TrackingProvider, null, createElement(Text, null, "today")))
      .then(() => rntl.screen.getByText("today").props.children as string);
  });
  expect(await shown).toBe("today");
  jest.dontMock("../auth/AuthProvider");
  jest.dontMock("../today/TodayProvider");
  jest.dontMock("../outbox/OutboxProvider");
});
