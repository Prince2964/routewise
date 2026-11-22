/**
 * Where the phone is, for an action (#16): the last known position if there is one, a fresh
 * fix if it comes within 3 s, and nothing at all when location is off or not allowed. Never
 * throws and never waits longer, so it can't hold up a delivery.
 */
import * as Location from "expo-location";
import type { LatLng } from "@routewise/shared";

export const FRESH_FIX_TIMEOUT_MS = 3_000;
/** A last known position older than this isn't "where the driver is". */
const LAST_KNOWN_MAX_AGE_MS = 10 * 60_000;

function toLatLng(p: Location.LocationObject | null | undefined): LatLng | null {
  return p ? { lat: p.coords.latitude, lng: p.coords.longitude } : null;
}

/**
 * Ask for "while using the app" permission. Call it where it makes sense to the driver (Start
 * route), not on every action. Resolves whether it was granted; never throws.
 */
export async function askForLocation(): Promise<boolean> {
  try {
    const now = await Location.getForegroundPermissionsAsync();
    if (now.granted) return true;
    if (!now.canAskAgain) return false;
    return (await Location.requestForegroundPermissionsAsync()).granted;
  } catch {
    return false;
  }
}

export async function currentLocation(timeoutMs = FRESH_FIX_TIMEOUT_MS): Promise<LatLng | null> {
  try {
    const permission = await Location.getForegroundPermissionsAsync();
    if (!permission.granted) return null;
  } catch {
    return null;
  }
  const last = Location.getLastKnownPositionAsync({ maxAge: LAST_KNOWN_MAX_AGE_MS }).catch(() => null);
  let timer: ReturnType<typeof setTimeout> | undefined;
  const fresh = Promise.race([
    Location.getCurrentPositionAsync({ accuracy: Location.Accuracy.Balanced }).catch(() => null),
    new Promise<null>((resolve) => {
      timer = setTimeout(() => resolve(null), timeoutMs);
    }),
  ]);
  try {
    return toLatLng(await fresh) ?? toLatLng(await last);
  } finally {
    clearTimeout(timer);
  }
}
