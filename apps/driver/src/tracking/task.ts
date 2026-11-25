/**
 * The background task the location service delivers fixes to (#17). Imported by the root
 * layout before anything renders: Android can start the app's JS just to run it, and a task
 * must be defined at the top level by then.
 */
import * as TaskManager from "expo-task-manager";

import { LOCATION_TASK, tracker } from "./device";
import type { RawLocation } from "./tracker";

TaskManager.defineTask<{ locations: RawLocation[] }>(LOCATION_TASK, async ({ data, error }) => {
  if (error || !data?.locations?.length) return;
  try {
    await tracker.onLocations(data.locations);
  } catch {
    // A fix lost is better than a crashed task: the next one comes in seconds.
  }
});
