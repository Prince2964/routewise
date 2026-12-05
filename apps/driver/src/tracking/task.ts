/**
 * The background task the location service delivers fixes to (#17). Imported by the root
 * layout before anything renders: Android can start the app's JS just to run it, and a task
 * must be defined at the top level by then.
 *
 * Only in a build that has the native modules (`trackingSupported`): an older build would
 * crash on loading them, so the modules are required here, not imported.
 */
import { trackingSupported } from "./native";
import type { RawLocation } from "./tracker";

if (trackingSupported()) {
  /* eslint-disable @typescript-eslint/no-require-imports */
  const TaskManager = require("expo-task-manager") as typeof import("expo-task-manager");
  const { LOCATION_TASK, tracker } = require("./device") as typeof import("./device");
  /* eslint-enable @typescript-eslint/no-require-imports */

  TaskManager.defineTask<{ locations: RawLocation[] }>(LOCATION_TASK, async ({ data, error }) => {
    if (error || !data?.locations?.length) return;
    try {
      await tracker.onLocations(data.locations);
    } catch {
      // A fix lost is better than a crashed task: the next one comes in seconds.
    }
  });
}
