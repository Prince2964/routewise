// Numbered stop markers that would overlap on screen are drawn as one marker ("3–5"), and
// regrouped on every zoom. Pure, so it's unit-tested without a map.

export type ScreenStop = { sequence: number; x: number; y: number };
export type StopGroup = { sequences: number[]; x: number; y: number };

/**
 * Greedy grouping in delivery order: a stop joins the first group whose centre is within
 * `radius` pixels, else starts a new one. Group centres are the mean of their stops.
 */
export function groupStops(stops: ScreenStop[], radius = 30): StopGroup[] {
  const groups: (StopGroup & { sx: number; sy: number })[] = [];
  for (const s of [...stops].sort((a, b) => a.sequence - b.sequence)) {
    const g = groups.find((g) => Math.hypot(g.x - s.x, g.y - s.y) < radius);
    if (g) {
      g.sequences.push(s.sequence);
      g.sx += s.x;
      g.sy += s.y;
      g.x = g.sx / g.sequences.length;
      g.y = g.sy / g.sequences.length;
    } else {
      groups.push({ sequences: [s.sequence], x: s.x, y: s.y, sx: s.x, sy: s.y });
    }
  }
  return groups.map(({ sequences, x, y }) => ({ sequences, x, y }));
}

/** [3] -> "3"; [3, 4, 5] -> "3–5"; [3, 7] -> "3,7"; [3, 7, 9, 12] -> "3,7+2". */
export function groupLabel(sequences: number[]): string {
  const s = [...sequences].sort((a, b) => a - b);
  if (s.length === 1) return String(s[0]);
  if (s[s.length - 1] - s[0] === s.length - 1) return `${s[0]}–${s[s.length - 1]}`;
  if (s.length <= 3) return s.join(",");
  return `${s[0]},${s[1]}+${s.length - 2}`;
}
