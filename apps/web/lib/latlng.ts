// Coordinates typed or pasted by a dispatcher.

export type LatLngValue = { lat: number; lng: number };

// Roughly India, with the islands (the API checks the same box).
const LAT: [number, number] = [6, 37.5];
const LNG: [number, number] = [68, 98];

/**
 * "28.5291, 77.2190", "28.5291 77.219", or a map link containing "@28.5291,77.2190" or
 * "?q=28.5291,77.2190" -> { lat, lng }. Returns an error message for anything else, including
 * points outside India (often latitude and longitude swapped).
 */
export function parseLatLng(text: string): LatLngValue | { error: string } {
  const s = text.trim();
  const m =
    /@(-?\d{1,2}\.\d+),\s*(-?\d{1,3}\.\d+)/.exec(s) ??
    /[?&](?:q|ll|query)=(-?\d{1,2}\.\d+),\s*(-?\d{1,3}\.\d+)/.exec(s) ??
    /^(-?\d{1,2}(?:\.\d+)?)\s*[,\s]\s*(-?\d{1,3}(?:\.\d+)?)$/.exec(s);
  if (!m) return { error: "Enter latitude, longitude, e.g. 28.5291, 77.2190" };
  const lat = Number(m[1]);
  const lng = Number(m[2]);
  if (!(lat >= LAT[0] && lat <= LAT[1] && lng >= LNG[0] && lng <= LNG[1])) {
    return { error: "That point is outside India: check the order (latitude first)" };
  }
  return { lat, lng };
}

export function formatLatLng(p: LatLngValue): string {
  return `${p.lat.toFixed(6)}, ${p.lng.toFixed(6)}`;
}
