/**
 * The ping buffer, twice: the SQLite one (its real SQL, run on Node's built-in SQLite) and the
 * memory one the other tests use, held to the same rules.
 */
import type { PingIn } from "@routewise/shared";

import { MAX_AGE_MS, MAX_ROWS, memoryPingBuffer, type PingBuffer, type PingDb, sqlitePingBuffer } from "./buffer";

// eslint-disable-next-line @typescript-eslint/no-require-imports
const { DatabaseSync } = require("node:sqlite") as {
  DatabaseSync: new (path: string) => {
    exec(sql: string): void;
    prepare(sql: string): { run(...p: unknown[]): unknown; all(...p: unknown[]): unknown[] };
  };
};

function nodeDb(): PingDb {
  const db = new DatabaseSync(":memory:");
  return {
    execAsync: async (sql) => db.exec(sql),
    runAsync: async (sql, ...params) => db.prepare(sql).run(...params),
    getAllAsync: async <T,>(sql: string, ...params: (string | number | null)[]) =>
      db.prepare(sql).all(...params).map((r) => ({ ...(r as object) })) as T[],
  };
}

const NOW = Date.UTC(2026, 10, 26, 6, 0, 0);
const ping = (msAgo: number, lat = 28.5): PingIn => ({ time: new Date(NOW - msAgo).toISOString(), lat, lng: 77.2 });

describe.each<[string, () => PingBuffer]>([
  ["sqlite", () => sqlitePingBuffer(async () => nodeDb())],
  ["memory", () => memoryPingBuffer()],
])("%s buffer", (_name, make) => {
  test("oldest first, one route per batch, per driver", async () => {
    const b = make();
    await b.add("u1", "r1", ping(30_000, 1));
    await b.add("u1", "r1", ping(20_000, 2));
    await b.add("u2", "r9", ping(15_000, 9));
    await b.add("u1", "r2", ping(10_000, 3));
    await b.add("u1", "r1", ping(5_000, 4));

    const first = await b.next("u1");
    expect(first.map((x) => [x.routeId, x.ping.lat])).toEqual([
      ["r1", 1],
      ["r1", 2],
      ["r1", 4],
    ]);
    await b.remove(first.map((x) => x.seq));
    expect((await b.next("u1")).map((x) => [x.routeId, x.ping.lat])).toEqual([["r2", 3]]);
    expect(await b.count("u1")).toBe(1);
    expect(await b.count("u2")).toBe(1);
    expect(await b.next("u1", 0)).toEqual([]);
  });

  test("at most 500 in a batch", async () => {
    const b = make();
    for (let i = 0; i < 501; i++) await b.add("u1", "r1", ping(600_000 - i * 1000));
    expect((await b.next("u1")).length).toBe(500);
  });

  test("a day at most: older pings and the oldest beyond the cap go", async () => {
    const b = make();
    await b.add("u1", "r1", ping(MAX_AGE_MS + 1_000, 1));
    await b.add("u1", "r1", ping(MAX_AGE_MS - 1_000, 2));
    await b.prune(NOW);
    expect((await b.next("u1")).map((x) => x.ping.lat)).toEqual([2]);
  });

  test("state survives, and can be cleared", async () => {
    const b = make();
    expect(await b.getState("active")).toBeNull();
    await b.setState("active", "x");
    await b.setState("active", "y");
    expect(await b.getState("active")).toBe("y");
    await b.setState("active", null);
    expect(await b.getState("active")).toBeNull();
  });
});

test("sqlite: the row cap keeps the newest MAX_ROWS per driver", async () => {
  const b = sqlitePingBuffer(async () => nodeDb());
  for (let i = 0; i < MAX_ROWS + 3; i++) await b.add("u1", "r1", ping(3_600_000 - i * 100, i));
  await b.add("u2", "r2", ping(1_000));
  await b.prune(NOW);
  expect(await b.count("u1")).toBe(MAX_ROWS);
  expect(await b.count("u2")).toBe(1);
  expect((await b.next("u1", 1))[0].ping.lat).toBe(3); // the 3 oldest went
});
