import * as Location from "expo-location";

import { askForLocation, currentLocation, FRESH_FIX_TIMEOUT_MS } from "./location";

jest.mock("expo-location", () => ({
  Accuracy: { Balanced: 3 },
  getForegroundPermissionsAsync: jest.fn(),
  requestForegroundPermissionsAsync: jest.fn(),
  getLastKnownPositionAsync: jest.fn(),
  getCurrentPositionAsync: jest.fn(),
}));

const L = jest.mocked(Location);
const at = (lat: number, lng: number) =>
  ({ coords: { latitude: lat, longitude: lng }, timestamp: 0 }) as Location.LocationObject;
const never = () => new Promise<never>(() => undefined);

beforeEach(() => {
  jest.useFakeTimers();
  jest.resetAllMocks();
  L.getForegroundPermissionsAsync.mockResolvedValue({ granted: true, canAskAgain: true } as never);
  L.getLastKnownPositionAsync.mockResolvedValue(at(28.5, 77.2));
  L.getCurrentPositionAsync.mockResolvedValue(at(28.6, 77.3));
});
afterEach(() => jest.useRealTimers());

test("a fresh fix when it comes quickly", async () => {
  await expect(currentLocation()).resolves.toEqual({ lat: 28.6, lng: 77.3 });
});

test("waits at most 3 s for a fresh fix, then uses the last known position", async () => {
  L.getCurrentPositionAsync.mockImplementation(never);
  let result: unknown = "pending";
  void currentLocation().then((r) => (result = r));
  await jest.advanceTimersByTimeAsync(FRESH_FIX_TIMEOUT_MS - 1);
  expect(result).toBe("pending");
  await jest.advanceTimersByTimeAsync(1);
  expect(result).toEqual({ lat: 28.5, lng: 77.2 });
});

test("no fix and no last known position: nothing, after 3 s", async () => {
  L.getCurrentPositionAsync.mockImplementation(never);
  L.getLastKnownPositionAsync.mockResolvedValue(null);
  const p = currentLocation();
  await jest.advanceTimersByTimeAsync(FRESH_FIX_TIMEOUT_MS);
  await expect(p).resolves.toBeNull();
});

test("location off or not allowed: nothing, at once, no GPS used", async () => {
  L.getForegroundPermissionsAsync.mockResolvedValue({ granted: false, canAskAgain: false } as never);
  await expect(currentLocation()).resolves.toBeNull();
  expect(L.getCurrentPositionAsync).not.toHaveBeenCalled();
});

test("errors never escape", async () => {
  L.getCurrentPositionAsync.mockRejectedValue(new Error("location services off"));
  L.getLastKnownPositionAsync.mockRejectedValue(new Error("nope"));
  await expect(currentLocation()).resolves.toBeNull();
  L.getForegroundPermissionsAsync.mockRejectedValue(new Error("module missing"));
  await expect(currentLocation()).resolves.toBeNull();
  await expect(askForLocation()).resolves.toBe(false);
});

test("asking: only when it can still ask", async () => {
  L.getForegroundPermissionsAsync.mockResolvedValue({ granted: false, canAskAgain: true } as never);
  L.requestForegroundPermissionsAsync.mockResolvedValue({ granted: true } as never);
  await expect(askForLocation()).resolves.toBe(true);
  L.getForegroundPermissionsAsync.mockResolvedValue({ granted: false, canAskAgain: false } as never);
  L.requestForegroundPermissionsAsync.mockClear();
  await expect(askForLocation()).resolves.toBe(false);
  expect(L.requestForegroundPermissionsAsync).not.toHaveBeenCalled();
});
