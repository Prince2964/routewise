import { route, today } from "./fixtures";
import {
  createTodayCache,
  dayIn,
  isCurrent,
  memoryRowStore,
  SCHEMA,
  sqliteRowStore,
  type RowStore,
  type SqliteDb,
} from "./cache";

// 2026-11-22 09:42 in India (04:12 UTC).
const MORNING = new Date("2026-11-22T04:12:00Z");

function setup(at = MORNING) {
  const store = memoryRowStore();
  let now = at;
  const cache = createTodayCache(store, () => now);
  return { store, cache, setNow: (d: Date) => void (now = d) };
}

test("dayIn: the date in the org's timezone, not the phone's", () => {
  expect(dayIn("Asia/Kolkata", new Date("2026-11-21T19:00:00Z"))).toBe("2026-11-22"); // 00:30 IST
  expect(dayIn("Asia/Kolkata", new Date("2026-11-21T18:00:00Z"))).toBe("2026-11-21"); // 23:30 IST
  expect(dayIn("Not/AZone", MORNING)).toBeNull();
});

test("a saved route comes back for the same driver, the same day", async () => {
  const { cache } = setup();
  await cache.save("u2", today(route()), '"v1"');
  const back = await cache.load("u2");
  expect(back?.body.route?.id).toBe("route-1");
  expect(back?.etag).toBe('"v1"');
  expect(back?.savedAt).toEqual(MORNING);
  expect(await cache.load("u3")).toBeNull(); // another driver on this phone
});

test("the next day it's deleted, not shown", async () => {
  const { cache, store, setNow } = setup();
  await cache.save("u2", today(route()), '"v1"');
  setNow(new Date("2026-11-22T18:31:00Z")); // 00:01 IST on the 23rd
  expect(await cache.load("u2")).toBeNull();
  expect(store.rows.size).toBe(0);
});

test("a 304 moves 'saved at' forward", async () => {
  const { cache, setNow } = setup();
  await cache.save("u2", today(route()), '"v1"');
  const later = new Date("2026-11-22T06:00:00Z");
  setNow(later);
  await cache.touch("u2");
  expect((await cache.load("u2"))?.savedAt).toEqual(later);
});

test("sign-out forgets every driver's route", async () => {
  const { cache, store } = setup();
  await cache.save("u2", today(route()), null);
  await cache.save("u3", today(null), null);
  await cache.clear();
  expect(store.rows.size).toBe(0);
});

test("a corrupt row is deleted", async () => {
  const { cache, store } = setup();
  store.rows.set("u2", { userId: "u2", day: "2026-11-22", body: "{not json", etag: null, savedAt: MORNING.toISOString() });
  expect(await cache.load("u2")).toBeNull();
  expect(store.rows.size).toBe(0);
});

test("a broken store never breaks the app", async () => {
  const fail = async () => {
    throw new Error("disk full");
  };
  const broken: RowStore = { get: fail, put: fail, touch: fail, remove: fail, removeAll: fail };
  const cache = createTodayCache(broken, () => MORNING);
  await expect(cache.load("u2")).resolves.toBeNull();
  await expect(cache.save("u2", today(route()), null)).resolves.toBeUndefined();
  await expect(cache.touch("u2")).resolves.toBeUndefined();
  await expect(cache.clear()).resolves.toBeUndefined();
});

test("without timezone support, a saved route counts for 12 hours", () => {
  const body = { ...today(route()), timezone: "Not/AZone" };
  expect(isCurrent(body, MORNING, new Date(MORNING.getTime() + 11 * 3600_000))).toBe(true);
  expect(isCurrent(body, MORNING, new Date(MORNING.getTime() + 13 * 3600_000))).toBe(false);
});

test("the SQLite store: creates its table once, binds parameters", async () => {
  const calls: { sql: string; params: unknown[] }[] = [];
  const db: SqliteDb = {
    execAsync: async (sql) => void calls.push({ sql, params: [] }),
    runAsync: async (sql, ...params) => void calls.push({ sql, params }),
    getFirstAsync: async <T,>(sql: string, ...params: (string | null)[]) => {
      calls.push({ sql, params });
      return { user_id: "u2", day: "2026-11-22", body: "{}", etag: null, saved_at: "x" } as T;
    },
  };
  const open = jest.fn(async () => db);
  const store = sqliteRowStore(open);
  await store.put({ userId: "u2", day: "2026-11-22", body: "{}", etag: '"v1"', savedAt: "x" });
  expect(await store.get("u2")).toEqual({ userId: "u2", day: "2026-11-22", body: "{}", etag: null, savedAt: "x" });
  await store.removeAll();
  expect(open).toHaveBeenCalledTimes(1);
  expect(calls[0].sql).toBe(SCHEMA);
  expect(calls.filter((c) => c.sql === SCHEMA)).toHaveLength(1);
  expect(calls[1].params).toEqual(["u2", "2026-11-22", "{}", '"v1"', "x"]);
  expect(calls[2].params).toEqual(["u2"]);
});

test("an ended route is saved without the customers' details, and forget deletes it (#60)", async () => {
  const { cache, store } = setup();
  const ended = route({ status: "completed", completedAt: "2026-11-22T12:00:00Z" });
  ended.stops[0] = { ...ended.stops[0], status: "delivered", codCollectedPaise: 49900 };
  await cache.save("u2", today(ended), '"v9"');
  const raw = store.rows.get("u2")!.body;
  for (const text of ["Customer 1", "+91900003", "Saket", "Ring twice", "Near the metro", "110017"]) {
    expect(raw).not.toContain(text);
  }
  const back = (await cache.load("u2"))!.body.route!;
  expect(back.stops.map((s) => s.status)).toEqual(["delivered", "pending", "pending"]);
  expect(back.stops[0]).toMatchObject({ codAmountPaise: 49900, codCollectedPaise: 49900, externalRef: "DEMO-S001" });

  await cache.forget("u2");
  expect(await cache.load("u2")).toBeNull();
});
