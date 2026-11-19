import { describe, expect, it } from "vitest";

import { groupLabel, groupStops } from "@/lib/stop-groups";

describe("groupStops", () => {
  it("keeps stops apart when they don't overlap", () => {
    const g = groupStops([
      { sequence: 1, x: 0, y: 0 },
      { sequence: 2, x: 50, y: 0 },
    ]);
    expect(g.map((x) => x.sequences)).toEqual([[1], [2]]);
  });

  it("merges overlapping stops (same building, or zoomed out) at their centre", () => {
    const g = groupStops([
      { sequence: 3, x: 110, y: 0 },
      { sequence: 1, x: 0, y: 0 },
      { sequence: 2, x: 10, y: 0 },
      { sequence: 4, x: 100, y: 0 },
      { sequence: 5, x: 0, y: 0 },
    ]);
    expect(g.map((x) => x.sequences)).toEqual([
      [1, 2, 5],
      [3, 4],
    ]);
    expect(g[1]).toMatchObject({ x: 105, y: 0 });
  });

  it("every stop ends up in exactly one group", () => {
    const stops = Array.from({ length: 40 }, (_, i) => ({ sequence: i + 1, x: (i * 7) % 60, y: (i * 13) % 45 }));
    const seen = groupStops(stops).flatMap((g) => g.sequences);
    expect(seen.sort((a, b) => a - b)).toEqual(stops.map((s) => s.sequence));
  });
});

describe("groupLabel", () => {
  it("labels singles, runs and scattered stops", () => {
    expect(groupLabel([3])).toBe("3");
    expect(groupLabel([5, 3, 4])).toBe("3–5");
    expect(groupLabel([3, 7])).toBe("3,7");
    expect(groupLabel([3, 7, 9])).toBe("3,7,9");
    expect(groupLabel([12, 3, 9, 7])).toBe("3,7+2");
  });
});
