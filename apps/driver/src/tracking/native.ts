/**
 * Does this build have the native modules location sharing needs (#17)? An app built before
 * #95 lacks expo-task-manager and expo-battery, and loading them there throws at startup. JS
 * updates reach old builds, so check first: without them the app runs, and the Today screen
 * asks the driver to update the app instead of sharing the location.
 */
import { requireOptionalNativeModule } from "expo";

export const TRACKING_MODULES = ["ExpoLocation", "ExpoTaskManager", "ExpoBattery"] as const;

/** True when every module is in the build. `find` is for tests. */
export function trackingSupported(find: (name: string) => unknown = requireOptionalNativeModule): boolean {
  return TRACKING_MODULES.every((m) => find(m) != null);
}
