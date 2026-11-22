/**
 * Where the outbox lives: SQLite on the phone (expo-sqlite, the app's private storage), a list
 * in memory for tests. Rows stay until the server has the action, across restarts and expired
 * logins; sign-out is blocked while any are left.
 */
import type { OutboxAction, OutboxStore } from "./outbox";

/** The subset of expo-sqlite's SQLiteDatabase this uses. */
export interface OutboxDb {
  execAsync(source: string): Promise<void>;
  runAsync(source: string, ...params: (string | number | null)[]): Promise<{ lastInsertRowId: number }>;
  getAllAsync<T>(source: string, ...params: (string | number | null)[]): Promise<T[]>;
}

export const OUTBOX_SCHEMA = `
CREATE TABLE IF NOT EXISTS outbox (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  id TEXT NOT NULL UNIQUE,
  user_id TEXT NOT NULL,
  kind TEXT NOT NULL,
  route_id TEXT NOT NULL,
  stop_id TEXT,
  body TEXT NOT NULL,
  status TEXT NOT NULL,
  attempts INTEGER NOT NULL,
  next_attempt_at INTEGER NOT NULL,
  error TEXT,
  server_status TEXT,
  created_at INTEGER NOT NULL
);`;

type Row = {
  seq: number;
  id: string;
  user_id: string;
  kind: OutboxAction["kind"];
  route_id: string;
  stop_id: string | null;
  body: string;
  status: OutboxAction["status"];
  attempts: number;
  next_attempt_at: number;
  error: string | null;
  server_status: string | null;
  created_at: number;
};

const COLUMNS: Record<string, string> = {
  status: "status",
  attempts: "attempts",
  nextAttemptAt: "next_attempt_at",
  error: "error",
  serverStatus: "server_status",
};

export function sqliteOutboxStore(open: () => Promise<OutboxDb>): OutboxStore {
  let db: Promise<OutboxDb> | null = null;
  const ready = () =>
    (db ??= open().then(async (d) => {
      await d.execAsync(OUTBOX_SCHEMA);
      return d;
    })).catch((e) => {
      db = null;
      throw e;
    });
  return {
    async all(userId) {
      const rows = await (await ready()).getAllAsync<Row>(
        "SELECT * FROM outbox WHERE user_id = ? ORDER BY seq",
        userId,
      );
      return rows.map((r) => ({
        seq: r.seq,
        id: r.id,
        userId: r.user_id,
        kind: r.kind,
        routeId: r.route_id,
        stopId: r.stop_id,
        body: JSON.parse(r.body),
        status: r.status,
        attempts: r.attempts,
        nextAttemptAt: r.next_attempt_at,
        error: r.error,
        serverStatus: r.server_status,
        createdAt: r.created_at,
      }));
    },
    async add(a) {
      const res = await (await ready()).runAsync(
        "INSERT INTO outbox (id, user_id, kind, route_id, stop_id, body, status, attempts, " +
          "next_attempt_at, error, server_status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        a.id,
        a.userId,
        a.kind,
        a.routeId,
        a.stopId,
        JSON.stringify(a.body),
        a.status,
        a.attempts,
        a.nextAttemptAt,
        a.error,
        a.serverStatus,
        a.createdAt,
      );
      return { ...a, seq: res.lastInsertRowId };
    },
    async update(id, patch) {
      const sets: string[] = [];
      const values: (string | number | null)[] = [];
      for (const [key, column] of Object.entries(COLUMNS)) {
        if (key in patch) {
          sets.push(`${column} = ?`);
          values.push((patch as Record<string, string | number | null>)[key] ?? null);
        }
      }
      if (!sets.length) return;
      await (await ready()).runAsync(`UPDATE outbox SET ${sets.join(", ")} WHERE id = ?`, ...values, id);
    },
    async remove(id) {
      await (await ready()).runAsync("DELETE FROM outbox WHERE id = ?", id);
    },
  };
}

export function memoryOutboxStore(): OutboxStore & { rows: OutboxAction[] } {
  const rows: OutboxAction[] = [];
  let seq = 0;
  return {
    rows,
    all: async (userId) => rows.filter((r) => r.userId === userId).map((r) => ({ ...r })),
    add: async (a) => {
      const row = { ...a, seq: ++seq };
      rows.push(row);
      return { ...row };
    },
    update: async (id, patch) => {
      const r = rows.find((x) => x.id === id);
      if (r) Object.assign(r, patch);
    },
    remove: async (id) => {
      const i = rows.findIndex((x) => x.id === id);
      if (i >= 0) rows.splice(i, 1);
    },
  };
}
