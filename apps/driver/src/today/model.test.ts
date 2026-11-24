import i18n from "../i18n";
import { route, stop, today } from "./fixtures";
import {
  daySummary,
  formatClock,
  isDone,
  formatRupees,
  formatWindow,
  mapsUrl,
  nextStop,
  progress,
  telUrl,
  withdrawnRoute,
} from "./model";

const t = i18n.t.bind(i18n);

function parse(url: string): { base: string; params: Record<string, string> } {
  const [base, query = ""] = url.split("?");
  const params = Object.fromEntries(
    query.split("&").map((kv) => kv.split("=").map(decodeURIComponent) as [string, string]),
  );
  return { base, params };
}

beforeEach(() => i18n.changeLanguage("en"));

test.each([
  [0, "12:00 AM"],
  [9 * 3600 + 30 * 60, "9:30 AM"],
  [12 * 3600, "12:00 PM"],
  [13 * 3600 + 5 * 60 + 59, "1:05 PM"],
  [23 * 3600 + 59 * 60, "11:59 PM"],
])("formatClock(%i) = %s", (s, out) => expect(formatClock(t, s)).toBe(out));

test("time windows, open on either side", () => {
  expect(formatWindow(t, 10 * 3600, 13 * 3600)).toBe("10:00 AM – 1:00 PM");
  expect(formatWindow(t, 10 * 3600, null)).toBe("After 10:00 AM");
  expect(formatWindow(t, null, 13 * 3600)).toBe("Before 1:00 PM");
  expect(formatWindow(t, null, null)).toBeNull();
});

test("times in Hindi", async () => {
  await i18n.changeLanguage("hi");
  expect(formatWindow(t, 10 * 3600, null)).toBe("10:00 AM के बाद");
});

test.each([
  [0, "₹0"],
  [49900, "₹499"],
  [12345, "₹123.45"],
  [4990000, "₹49,900"],
  [12345678900, "₹12,34,56,789"],
])("formatRupees(%i) = %s (Indian grouping)", (p, out) => expect(formatRupees(p)).toBe(out));

test("progress and the next stop skip what's done", () => {
  const r = route({}, 4);
  r.stops[0].status = "delivered";
  r.stops[1].status = "failed";
  expect(progress(r)).toEqual({ done: 2, total: 4 });
  expect(nextStop(r)?.id).toBe("stop-3");
  r.stops[2].status = "skipped";
  r.stops[3].status = "delivered";
  expect(nextStop(r)).toBeNull();
});

test("Navigate goes to the pin, or the address when there's no pin", () => {
  const pinned = parse(mapsUrl(stop(1)));
  expect(pinned.base).toBe("https://www.google.com/maps/dir/");
  expect(pinned.params).toEqual({
    api: "1",
    destination: "28.521,77.21",
    travelmode: "driving",
    dir_action: "navigate",
  });
  const unpinned = parse(mapsUrl(stop(2, { location: null })));
  expect(unpinned.params.destination).toBe("House 2, Saket, Delhi NCR, 110017");
});

test("telUrl keeps only digits and +", () => {
  expect(telUrl("+91 90000 30001")).toBe("tel:+919000030001");
});

describe("withdrawn", () => {
  const mine = route();
  test("no earlier route: nothing withdrawn", () => {
    expect(withdrawnRoute(null, today(null))).toBeNull();
    expect(withdrawnRoute(today(null), today(mine))).toBeNull();
  });
  test("same route again: not withdrawn", () => {
    expect(withdrawnRoute(today(mine), today(route({ status: "in_progress" })))).toBeNull();
  });
  test("route gone (unpublished or given to another driver)", () => {
    expect(withdrawnRoute(today(mine), today(null))?.id).toBe("route-1");
  });
  test("a different route instead", () => {
    expect(withdrawnRoute(today(mine), today(route({ id: "route-2" })))?.id).toBe("route-1");
  });
  test("a new day is not a withdrawal", () => {
    expect(withdrawnRoute(today(mine, "2026-11-21"), today(null, "2026-11-22"))).toBeNull();
  });
});

describe("daySummary (#60)", () => {
  test("counts, cash to hand in, and amounts that differ from what was due", () => {
    const r = route({ status: "in_progress" }, 5);
    r.stops[0] = { ...r.stops[0], status: "delivered", codAmountPaise: 49900, codCollectedPaise: 45000 };
    r.stops[1] = { ...r.stops[1], status: "delivered", codAmountPaise: 20000, codCollectedPaise: 20000 };
    r.stops[2] = { ...r.stops[2], status: "delivered", codAmountPaise: 0, codCollectedPaise: null };
    r.stops[3] = { ...r.stops[3], status: "failed" };
    const s = daySummary(r);
    expect(s).toMatchObject({ delivered: 3, failed: 1, notAttempted: 1, cashPaise: 65000 });
    expect(s.cashMismatches.map((m) => [m.stop.sequence, m.duePaise, m.collectedPaise])).toEqual([[1, 49900, 45000]]);
  });

  test("after the end, not attempted stops are counted, and they're done", () => {
    const r = route({ status: "completed" }, 2);
    r.stops[1] = { ...r.stops[1], status: "not_attempted" };
    expect(daySummary(r)).toMatchObject({ delivered: 0, failed: 0, notAttempted: 2, cashPaise: 0 });
    expect(isDone(r.stops[1])).toBe(true);
    expect(nextStop({ ...r, stops: [r.stops[1]] })).toBeNull();
  });
});

describe("daySummary: cash it can't know (#60 retest)", () => {
  test("a cash delivery with no amount on the phone makes the cash unknown, never 0", () => {
    const r = route({ status: "in_progress" }, 3);
    // Saved before the server sent codCollectedPaise: the field isn't there at all.
    r.stops[0] = { ...r.stops[0], status: "delivered", codAmountPaise: 90000 };
    delete (r.stops[0] as { codCollectedPaise?: unknown }).codCollectedPaise;
    r.stops[1] = { ...r.stops[1], status: "delivered", codAmountPaise: 90000, codCollectedPaise: 90000 };
    expect(daySummary(r).cashPaise).toBeNull();
  });

  test("prepaid deliveries without the field are still known: nothing to collect", () => {
    const r = route({ status: "in_progress" }, 2);
    r.stops[0] = { ...r.stops[0], status: "delivered", codAmountPaise: 0 };
    r.stops[1] = { ...r.stops[1], status: "delivered", codAmountPaise: 90000, codCollectedPaise: 90000 };
    expect(daySummary(r).cashPaise).toBe(90000);
  });
});
