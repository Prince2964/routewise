/**
 * The ping buffer (#17): every kept fix is saved in SQLite first and sent from there, so pings
 * taken offline (or while the server is down) go later, oldest first, in batches of up to 500.
 * At most a day is kept: older pings are dropped, and so is anything beyond `MAX_ROWS` per
 * driver. Also a small key-value table for the tracker's own state (the install's device ID,
 * which route is being tracked), which must survive the app being closed.
 */
import { MAX_PINGS_PER_BATCH, type PingIn } from "@routewise/shared";

export const MAX_AGE_MS = 24 * 3600 * 1000;
/** A day of pings at one every 10 s. */
export const MAX_ROWS = 8640;

/** The subset of expo-sqlite's SQLiteDatabase this uses. */
export interface PingDb {
  execAsync(source: string): Promise<void>;
  runAsync(source: string, ...params: (string | number | null)[]): Promise<unknown>;
  getAllAsync<T>(source: string, ...params: (string | number | null)[]): Promise<T[]>;
}

export const PING_SCHEMA = `
CREATE TABLE IF NOT EXISTS pings (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id TEXT NOT NULL,
  route_id TEXT,
  time_ms INTEGER NOT NULL,
  ping TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_pings_user ON pings (user_id, seq);
CREATE TABLE IF NOT EXISTS tracking_state (key TEXT PRIMARY KEY, value TEXT NOT NULL);`;

export type Buffered = { seq: number; routeId: string | null; ping: PingIn };

export interface PingBuffer {
  add(userId: string, routeId: string | null, ping: PingIn): Promise<void>;
  /** The oldest pings of the oldest route waiting (one batch: a batch is for one route). */
  next(userId: string, limit?: number): Promise<Buffered[]>;
  remove(seqs: number[]): Promise<void>;
  count(userId: string): Promise<number>;
  /** Drop pings over a day old, and the oldest beyond `MAX_ROWS` per driver. */
  prune(nowMs: number): Promise<void>;
  getState(key: string): Promise<string | null>;
  setState(key: string, value: string | null): Promise<void>;
}

type Row = { seq: number; route_id: string | null; ping: string };

export function sqlitePingBuffer(open: () => Promise<PingDb>): PingBuffer {
  let db: Promise<PingDb> | null = null;
  const ready = () =>
    (db ??= open().then(async (d) => {
      await d.execAsync(PING_SCHEMA);
      return d;
    })).catch((e) => {
      db = null;
      throw e;
    });
  return {
    async add(userId, routeId, ping) {
      await (await ready()).runAsync(
        "INSERT INTO pings (user_id, route_id, time_ms, ping) VALUES (?, ?, ?, ?)",
        userId,
        routeId,
        Date.parse(ping.time),
        JSON.stringify(ping),
      );
    },
    async next(userId, limit = MAX_PINGS_PER_BATCH) {
      const d = await ready();
      const first = await d.getAllAsync<Row>(
        "SELECT seq, route_id, ping FROM pings WHERE user_id = ? ORDER BY seq LIMIT 1",
        userId,
      );
      if (!first.length) return [];
      const route = first[0].route_id;
      const rows = await d.getAllAsync<Row>(
        route === null
          ? "SELECT seq, route_id, ping FROM pings WHERE user_id = ? AND route_id IS NULL ORDER BY seq LIMIT ?"
          : "SELECT seq, route_id, ping FROM pings WHERE user_id = ? AND route_id = ? ORDER BY seq LIMIT ?",
        ...(route === null ? [userId, limit] : [userId, route, limit]),
      );
      return rows.map((r) => ({ seq: r.seq, routeId: r.route_id, ping: JSON.parse(r.ping) as PingIn }));
    },
    async remove(seqs) {
      if (!seqs.length) return;
      await (await ready()).runAsync(`DELETE FROM pings WHERE seq IN (${seqs.map(() => "?").join(",")})`, ...seqs);
    },
    async count(userId) {
      const rows = await (await ready()).getAllAsync<{ n: number }>(
        "SELECT count(*) AS n FROM pings WHERE user_id = ?",
        userId,
      );
      return rows[0]?.n ?? 0;
    },
    async prune(nowMs) {
      const d = await ready();
      await d.runAsync("DELETE FROM pings WHERE time_ms < ?", nowMs - MAX_AGE_MS);
      await d.runAsync(
        "DELETE FROM pings WHERE seq IN (SELECT seq FROM (SELECT seq, ROW_NUMBER() OVER " +
          "(PARTITION BY user_id ORDER BY seq DESC) AS n FROM pings) WHERE n > ?)",
        MAX_ROWS,
      );
    },
    async getState(key) {
      const rows = await (await ready()).getAllAsync<{ value: string }>(
        "SELECT value FROM tracking_state WHERE key = ?",
        key,
      );
      return rows[0]?.value ?? null;
    },
    async setState(key, value) {
      const d = await ready();
      if (value === null) await d.runAsync("DELETE FROM tracking_state WHERE key = ?", key);
      else await d.runAsync("INSERT OR REPLACE INTO tracking_state (key, value) VALUES (?, ?)", key, value);
    },
  };
}

/** For tests: the same rules over arrays. */
export function memoryPingBuffer(): PingBuffer & { rows: (Buffered & { userId: string })[] } {
  const rows: (Buffered & { userId: string })[] = [];
  const state = new Map<string, string>();
  let seq = 0;
  return {
    rows,
    add: async (userId, routeId, ping) => void rows.push({ seq: ++seq, userId, routeId, ping }),
    next: async (userId, limit = MAX_PINGS_PER_BATCH) => {
      const mine = rows.filter((r) => r.userId === userId);
      if (!mine.length) return [];
      const route = mine[0].routeId;
      return mine
        .filter((r) => r.routeId === route)
        .slice(0, limit)
        .map(({ seq: s, routeId, ping }) => ({ seq: s, routeId, ping }));
    },
    remove: async (seqs) => {
      for (const s of seqs) {
        const i = rows.findIndex((r) => r.seq === s);
        if (i >= 0) rows.splice(i, 1);
      }
    },
    count: async (userId) => rows.filter((r) => r.userId === userId).length,
    prune: async (nowMs) => {
      const keepRow = (r: Buffered) => Date.parse(r.ping.time) >= nowMs - MAX_AGE_MS;
      const kept = rows.filter(keepRow);
      const perUser = new Map<string, number>();
      const out = [...kept].reverse().filter((r) => {
        const n = (perUser.get(r.userId) ?? 0) + 1;
        perUser.set(r.userId, n);
        return n <= MAX_ROWS;
      });
      rows.splice(0, rows.length, ...out.reverse());
    },
    getState: async (key) => state.get(key) ?? null,
    setState: async (key, value) => {
      if (value === null) state.delete(key);
      else state.set(key, value);
    },
  };
}
