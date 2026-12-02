/**
 * The tracker wired to the phone (#17): expo-location's foreground service, expo-battery, and
 * the ping buffer in the app's SQLite database. `LOCATION_TASK` is defined in task.ts, which
 * the app imports first thing (a task must be defined before Android delivers to it).
 */
import * as Battery from "expo-battery";
import * as Crypto from "expo-crypto";
import * as Location from "expo-location";
import * as SQLite from "expo-sqlite";
import { PermissionsAndroid, Platform } from "react-native";

import i18n from "../i18n";
import { colors } from "../theme";
import { sqlitePingBuffer, type PingDb } from "./buffer";
import { type LocationService, Tracker } from "./tracker";

export const LOCATION_TASK = "routewise-live-location";

export const deviceLocation: LocationService = {
  async start({ intervalMs }) {
    await Location.startLocationUpdatesAsync(LOCATION_TASK, {
      // Wi-Fi and cell towers where they're enough; GPS only when needed.
      accuracy: Location.Accuracy.Balanced,
      timeInterval: intervalMs,
      distanceInterval: 0, // parked vans still report (once a minute, by the policy)
      deferredUpdatesInterval: intervalMs,
      pausesUpdatesAutomatically: false,
      foregroundService: {
        notificationTitle: i18n.t("tracking.notificationTitle"),
        notificationBody: i18n.t("tracking.notificationBody"),
        notificationColor: colors.brand,
        // Swiping the app away doesn't stop the route's tracking; End route does.
        killServiceOnDestroy: false,
      },
    });
  },
  async stop() {
    await Location.stopLocationUpdatesAsync(LOCATION_TASK);
  },
  async isStarted() {
    return Location.hasStartedLocationUpdatesAsync(LOCATION_TASK);
  },
};

async function allowNotifications(): Promise<void> {
  // Android 13+: without this the service still runs, but its notification is hidden.
  if (Platform.OS === "android" && Number(Platform.Version) >= 33) {
    await PermissionsAndroid.request("android.permission.POST_NOTIFICATIONS" as never);
  }
}

export const tracker = new Tracker({
  buffer: sqlitePingBuffer(() => SQLite.openDatabaseAsync("routewise-driver.db") as unknown as Promise<PingDb>),
  location: deviceLocation,
  battery: async () => {
    const level = await Battery.getBatteryLevelAsync();
    return level >= 0 ? level : null;
  },
  allowNotifications,
  uuid: Crypto.randomUUID,
  now: Date.now,
});
