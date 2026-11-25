/**
 * Which GPS fixes become pings (#17), and how often to ask the GPS. Pure, so it's tested alone.
 *
 * - Moving: one ping every 10 s or 50 m, whichever comes later (both must have passed).
 * - Parked (moved less than 50 m): one a minute, so the console still sees "last seen".
 * - Battery under 20%: at most one a minute; under 10%: one every 2 minutes.
 *
 * The phone asks the GPS for a fix every `gpsIntervalMs(battery)` at balanced accuracy (Wi-Fi
 * and cell towers where they're enough). That request can only change while the app is open
 * (Android refuses to restart a location service from the background), so the rules above are
 * also applied fix by fix here, whatever the GPS delivers.
 */
export const MOVING_GAP_S = 10;
export const MOVED_M = 50;
export const PARKED_GAP_S = 60;
export const LOW_BATTERY = 0.2;
export const LOW_BATTERY_GAP_S = 60;
export const CRITICAL_BATTERY = 0.1;
export const CRITICAL_BATTERY_GAP_S = 120;

/** One fix, as kept: `time` in ms since the epoch (when the fix was taken). */
export type Fix = {
  time: number;
  lat: number;
  lng: number;
  accuracyM: number | null;
  speedMps: number | null;
  headingDeg: number | null;
};

/** Great-circle distance in meters. */
export function distanceM(a: Pick<Fix, "lat" | "lng">, b: Pick<Fix, "lat" | "lng">): number {
  const R = 6_371_000;
  const rad = Math.PI / 180;
  const dLat = (b.lat - a.lat) * rad;
  const dLng = (b.lng - a.lng) * rad;
  const h = Math.sin(dLat / 2) ** 2 + Math.cos(a.lat * rad) * Math.cos(b.lat * rad) * Math.sin(dLng / 2) ** 2;
  return 2 * R * Math.asin(Math.sqrt(h));
}

/** The shortest gap between pings the battery allows (battery 0..1, null if unknown). */
function batteryGapS(battery: number | null): number {
  if (battery === null || battery < 0) return 0;
  if (battery < CRITICAL_BATTERY) return CRITICAL_BATTERY_GAP_S;
  if (battery < LOW_BATTERY) return LOW_BATTERY_GAP_S;
  return 0;
}

/** Keep `fix` as a ping, given the last one kept? */
export function keep(last: Fix | null, fix: Fix, battery: number | null): boolean {
  if (!last) return true;
  const gapS = (fix.time - last.time) / 1000;
  if (gapS <= 0) return false; // older or the same fix again
  if (gapS < batteryGapS(battery)) return false;
  if (gapS >= PARKED_GAP_S) return true;
  return gapS >= MOVING_GAP_S && distanceM(last, fix) >= MOVED_M;
}

/** How often to ask the GPS for a fix, set when tracking starts or the app comes back. */
export function gpsIntervalMs(battery: number | null): number {
  return Math.max(MOVING_GAP_S, batteryGapS(battery)) * 1000;
}
