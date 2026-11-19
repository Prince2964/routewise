// Encoded polylines (Google's algorithm), precision 6 as the API sends them
// (api/app/plans/polyline.py). Returns [lat, lng] pairs.

export function decodePolyline(text: string, precision = 6): [number, number][] {
  const factor = 10 ** precision;
  const points: [number, number][] = [];
  let i = 0;
  let lat = 0;
  let lng = 0;
  while (i < text.length) {
    const deltas: number[] = [];
    for (let k = 0; k < 2; k++) {
      let shift = 0;
      let result = 0;
      let b: number;
      do {
        if (i >= text.length) throw new RangeError("truncated polyline");
        b = text.charCodeAt(i++) - 63;
        // Multiplication, not <<: values can exceed 31 bits at precision 6.
        result += (b & 0x1f) * 2 ** shift;
        shift += 5;
      } while (b >= 0x20);
      deltas.push(result % 2 ? -(result + 1) / 2 : result / 2);
    }
    lat += deltas[0];
    lng += deltas[1];
    points.push([lat / factor, lng / factor]);
  }
  return points;
}
