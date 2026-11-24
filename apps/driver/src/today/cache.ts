/**
 * The last /v1/driver/today answer, kept on the phone (#15) so the route shows with no signal
 * ("Offline. Showing the route from 9:42 AM.") and a withdrawal is noticed after a restart.
 *
 * It holds customer data (names, phones, addresses), so it lives only as long as it's useful:
 * - one row per driver; a row is only ever read back for the same driver and the same day;
 * - a row for another day (in the org's timezone) is deleted when read;
 * - everything is deleted at sign-out, including when the login expires;
 * - when the route ends (#60) the row is deleted, and an ended route is only ever saved
 *   without the customers' details (`withoutCustomers`; the server leaves them out too).
 *
 * `createTodayCache` holds the rules and runs over any `RowStore`: SQLite on the phone
 * (expo-sqlite, in the app's private storage), a Map in tests.
 */
import type { DriverToday } from "@routewise/shared";

export type Cached = {
  body: DriverToday;
  etag: string | null;
  /** When the server last confirmed `body` (a 200 or a 304), phone clock. */
  savedAt: Date;
};

export interface TodayCache {
  load(userId: string): Promise<Cached | null>;
  save(userId: string, body: DriverToday, etag: string | null): Promise<void>;
  /** A 304: `body` is still current as of now. */
  touch(userId: string): Promise<void>;
  /** The route ended (#60): delete this driver's saved route. */
  forget(userId: string): Promise<void>;
  /** Sign-out: forget every driver's route. */
  clear(): Promise<void>;
}

/** The answer with no customer names, phones, addresses, pins or notes (an ended route). */
export function withoutCustomers(body: DriverToday): DriverToday {
  if (!body.route) return body;
  return {
    ...body,
    route: {
      ...body.route,
      stops: body.route.stops.map((s) => ({
        ...s,
        customerName: null,
        customerPhone: null,
        address: null,
        landmark: null,
        pincode: null,
        location: null,
        notes: null,
      })),
    },
  };
}

export type Row = { userId: string; day: string; body: string; etag: string | null; savedAt: string };

export interface RowStore {
  get(userId: string): Promise<Row | null>;
  put(row: Row): Promise<void>;
  touch(userId: string, savedAt: string): Promise<void>;
  remove(userId: string): Promise<void>;
  removeAll(): Promise<void>;
}

/** Today's date (YYYY-MM-DD) in `timezone`, or null when the phone can't tell. */
export function dayIn(timezone: string, at: Date): string | null {
  try {
    const parts = new Intl.DateTimeFormat("en-CA", {
      timeZone: timezone,
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
    }).formatToParts(at);
    const get = (type: string) => parts.find((p) => p.type === type)?.value;
    const [y, m, d] = [get("year"), get("month"), get("day")];
    return y && m && d ? `${y}-${m}-${d}` : null;
  } catch {
    return null;
  }
}

/** Whether a saved answer is still for today. Without timezone support, it must be < 12 h old. */
export function isCurrent(body: DriverToday, savedAt: Date, now: Date): boolean {
  const today = dayIn(body.timezone, now);
  if (today !== null) return today === body.date;
  const age = now.getTime() - savedAt.getTime();
  return age >= 0 && age < 12 * 3600 * 1000;
}

export function createTodayCache(store: RowStore, now: () => Date = () => new Date()): TodayCache {
  return {
    async load(userId) {
      let row: Row | null;
      try {
        row = await store.get(userId);
      } catch {
        return null; // a broken cache never blocks the app
      }
      if (!row) return null;
      let body: DriverToday;
      try {
        body = JSON.parse(row.body) as DriverToday;
      } catch {
        await store.remove(userId).catch(() => undefined);
        return null;
      }
      const savedAt = new Date(row.savedAt);
      if (Number.isNaN(savedAt.getTime()) || !isCurrent(body, savedAt, now())) {
        await store.remove(userId).catch(() => undefined); // the day is over: delete it
        return null;
      }
      return { body, etag: row.etag, savedAt };
    },
    async save(userId, body, etag) {
      const kept = body.route?.status === "completed" ? withoutCustomers(body) : body;
      await store
        .put({ userId, day: body.date, body: JSON.stringify(kept), etag, savedAt: now().toISOString() })
        .catch(() => undefined);
    },
    async forget(userId) {
      await store.remove(userId).catch(() => undefined);
    },
    async touch(userId) {
      await store.touch(userId, now().toISOString()).catch(() => undefined);
    },
    async clear() {
      await store.removeAll().catch(() => undefined);
    },
  };
}

/** The subset of expo-sqlite's SQLiteDatabase this uses. */
export interface SqliteDb {
  execAsync(source: string): Promise<void>;
  runAsync(source: string, ...params: (string | null)[]): Promise<unknown>;
  getFirstAsync<T>(source: string, ...params: (string | null)[]): Promise<T | null>;
}

export const SCHEMA = `
CREATE TABLE IF NOT EXISTS today_cache (
  user_id TEXT PRIMARY KEY NOT NULL,
  day TEXT NOT NULL,
  body TEXT NOT NULL,
  etag TEXT,
  saved_at TEXT NOT NULL
);`;

/** SQLite rows. Opens (and creates the table) on first use. */
export function sqliteRowStore(open: () => Promise<SqliteDb>): RowStore {
  let db: Promise<SqliteDb> | null = null;
  const ready = () =>
    (db ??= open().then(async (d) => {
      await d.execAsync(SCHEMA);
      return d;
    })).catch((e) => {
      db = null; // try again next time
      throw e;
    });
  return {
    async get(userId) {
      const r = await (await ready()).getFirstAsync<{
        user_id: string;
        day: string;
        body: string;
        etag: string | null;
        saved_at: string;
      }>("SELECT user_id, day, body, etag, saved_at FROM today_cache WHERE user_id = ?", userId);
      return r ? { userId: r.user_id, day: r.day, body: r.body, etag: r.etag, savedAt: r.saved_at } : null;
    },
    async put(row) {
      await (await ready()).runAsync(
        "INSERT OR REPLACE INTO today_cache (user_id, day, body, etag, saved_at) VALUES (?, ?, ?, ?, ?)",
        row.userId,
        row.day,
        row.body,
        row.etag,
        row.savedAt,
      );
    },
    async touch(userId, savedAt) {
      await (await ready()).runAsync("UPDATE today_cache SET saved_at = ? WHERE user_id = ?", savedAt, userId);
    },
    async remove(userId) {
      await (await ready()).runAsync("DELETE FROM today_cache WHERE user_id = ?", userId);
    },
    async removeAll() {
      await (await ready()).runAsync("DELETE FROM today_cache");
    },
  };
}

export function memoryRowStore(): RowStore & { rows: Map<string, Row> } {
  const rows = new Map<string, Row>();
  return {
    rows,
    get: async (id) => rows.get(id) ?? null,
    put: async (row) => void rows.set(row.userId, row),
    touch: async (id, savedAt) => {
      const r = rows.get(id);
      if (r) rows.set(id, { ...r, savedAt });
    },
    remove: async (id) => void rows.delete(id),
    removeAll: async () => rows.clear(),
  };
}
