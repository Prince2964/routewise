import { backoffMs, isStuck, Outbox, STUCK_AFTER, type NewAction, type OutboxAction, type SendResult } from "./outbox";
import { memoryOutboxStore, OUTBOX_MIGRATIONS, OUTBOX_SCHEMA, sqliteOutboxStore, type OutboxDb } from "./store";

const USER = "u2";

let n = 0;
function failed(stopId: string, routeId = "route-1"): NewAction {
  const id = `cid-${++n}`;
  return {
    id,
    userId: USER,
    kind: "complete_stop",
    routeId,
    stopId,
    body: { clientActionId: id, outcome: "failed", failureReason: "refused" },
  };
}
function started(routeId = "route-1"): NewAction {
  const id = `cid-${++n}`;
  return { id, userId: USER, kind: "start_route", routeId, stopId: null, body: { clientActionId: id } };
}

/** `answers`: what the server says to each send, in order (the last one repeats). */
function setup(answers: SendResult[] = [{ kind: "ok", body: {} }]) {
  const store = memoryOutboxStore();
  const sentIds: string[] = [];
  let i = 0;
  const send = jest.fn(async (a: OutboxAction): Promise<SendResult> => {
    sentIds.push(a.id);
    return answers[Math.min(i++, answers.length - 1)];
  });
  const onSent = jest.fn();
  const changes: OutboxAction[][] = [];
  const outbox = new Outbox({ store, send, onSent, onChange: (a) => changes.push([...a]) });
  return { store, send, sentIds, onSent, changes, outbox };
}

async function settle(ms = 0) {
  await jest.advanceTimersByTimeAsync(ms);
}

beforeEach(() => {
  jest.useFakeTimers({ now: new Date("2026-11-22T04:12:00Z") });
  n = 0;
});
afterEach(() => jest.useRealTimers());

test("backoff: 5 s, doubling, capped at 5 minutes", () => {
  expect([1, 2, 3, 4, 5, 6, 7, 8, 20].map(backoffMs)).toEqual([
    5_000, 10_000, 20_000, 40_000, 80_000, 160_000, 300_000, 300_000, 300_000,
  ]);
});

test("saved before it's sent, sent in order, removed once the server has it", async () => {
  const store = memoryOutboxStore();
  const seen: { id: string; stored: boolean }[] = [];
  const onSent = jest.fn();
  const outbox = new Outbox({
    store,
    onSent,
    send: async (x) => {
      seen.push({ id: x.id, stored: store.rows.some((r) => r.id === x.id) });
      return { kind: "ok", body: {} };
    },
  });
  await outbox.load(USER);
  const a = started();
  const b = failed("stop-1");
  const c = failed("stop-2");
  await outbox.enqueue(a);
  await outbox.enqueue(b);
  await outbox.enqueue(c);
  await settle();
  // Every action was already in the store when it went out.
  expect(seen).toEqual([a, b, c].map((x) => ({ id: x.id, stored: true })));
  expect(store.rows).toEqual([]);
  expect(onSent).toHaveBeenCalled();
});

test("no network: retried with backoff, then sent", async () => {
  const { outbox, store, sentIds } = setup([
    { kind: "retry", code: "network" },
    { kind: "retry", code: "network" },
    { kind: "ok", body: {} },
  ]);
  await outbox.load(USER);
  const a = failed("stop-1");
  await outbox.enqueue(a);
  await settle();
  expect(sentIds).toHaveLength(1);
  expect(store.rows[0]).toMatchObject({ attempts: 1, error: "network", status: "queued" });

  await settle(4_999);
  expect(sentIds).toHaveLength(1);
  await settle(1); // 5 s
  expect(sentIds).toHaveLength(2);
  await settle(9_999);
  expect(sentIds).toHaveLength(2);
  await settle(1); // 10 s more
  expect(sentIds).toEqual([a.id, a.id, a.id]); // the same clientActionId every time
  expect(store.rows).toEqual([]);
});

/** A server that answers per action: `failing` IDs get `answer`, everything else is accepted. */
function serverFailing(failing: Set<string>, answer: SendResult = { kind: "retry", code: "internal_error" }) {
  const store = memoryOutboxStore();
  const sentIds: string[] = [];
  const send = jest.fn(async (a: OutboxAction): Promise<SendResult> => {
    sentIds.push(a.id);
    return failing.has(a.id) ? answer : { kind: "ok", body: {} };
  });
  const outbox = new Outbox({ store, send });
  return { store, sentIds, outbox };
}

test("a 5xx is retried; the same stop's later update waits, other stops don't", async () => {
  const a = failed("stop-1");
  const sameStop = failed("stop-1");
  const other = failed("stop-2");
  const failing = new Set([a.id]);
  const { outbox, sentIds, store } = serverFailing(failing);
  await outbox.load(USER);
  await outbox.enqueue(a);
  await outbox.enqueue(sameStop);
  await outbox.enqueue(other);
  await settle();
  expect(sentIds).toEqual([a.id, other.id]); // `other` didn't wait for `a`
  expect(store.rows.map((r) => r.id)).toEqual([a.id, sameStop.id]);

  failing.clear();
  await settle(5_000); // a's backoff
  expect(sentIds).toEqual([a.id, other.id, a.id, sameStop.id]);
  expect(store.rows).toEqual([]);
});

test("an update stuck on an old route never holds up a new route", async () => {
  const oldDelivery = failed("old-stop", "route-old");
  const failing = new Set([oldDelivery.id]);
  const { outbox, sentIds, store } = serverFailing(failing);
  await outbox.load(USER);
  await outbox.enqueue(oldDelivery);
  await settle();
  const start = started("route-new");
  const first = failed("new-stop-1", "route-new");
  await outbox.enqueue(start);
  await outbox.enqueue(first);
  await settle();
  expect(sentIds).toEqual([oldDelivery.id, start.id, first.id]);
  expect(store.rows.map((r) => r.id)).toEqual([oldDelivery.id]);
});

function ended(routeId = "route-1"): NewAction {
  const id = `cid-${++n}`;
  return { id, userId: USER, kind: "complete_route", routeId, stopId: null, body: { clientActionId: id } };
}

test("End route waits for everything earlier on its route, not other routes (#60)", async () => {
  const stop = failed("stop-1");
  const other = failed("old-stop", "route-old");
  const failing = new Set([stop.id, other.id]);
  const { outbox, sentIds, store } = serverFailing(failing);
  await outbox.load(USER);
  await outbox.enqueue(other);
  await outbox.enqueue(stop);
  const end = ended();
  await outbox.enqueue(end);
  await settle();
  expect(sentIds).toEqual([other.id, stop.id]); // the End waits for stop-1, not route-old
  failing.delete(stop.id);
  await settle(5_000);
  expect(sentIds.slice(-2)).toEqual([stop.id, end.id]);
  expect(store.rows.map((r) => r.id)).toEqual([other.id]);
});

test("a stop's updates still wait for their route's Start", async () => {
  const start = started("route-1");
  const failing = new Set([start.id]);
  const { outbox, sentIds } = serverFailing(failing);
  await outbox.load(USER);
  await outbox.enqueue(start);
  await outbox.enqueue(failed("stop-1"));
  await settle();
  expect(sentIds).toEqual([start.id]);
  failing.clear();
  await settle(5_000);
  expect(sentIds).toHaveLength(3);
});

test(`after ${STUCK_AFTER} server errors an update is stuck, and Try again sends it now`, async () => {
  const a = failed("stop-1");
  const failing = new Set([a.id]);
  const { outbox, sentIds, store } = serverFailing(failing);
  await outbox.load(USER);
  await outbox.enqueue(a);
  await settle(5_000 + 10_000);
  expect(sentIds).toHaveLength(STUCK_AFTER);
  expect(isStuck(store.rows[0])).toBe(true);
  expect(store.rows[0]).toMatchObject({ status: "queued", error: "internal_error" });

  failing.clear();
  await outbox.retry(a.id); // without waiting for the 20 s backoff
  expect(sentIds).toHaveLength(STUCK_AFTER + 1);
  expect(store.rows).toEqual([]);
});

test("no signal is never 'stuck', however long it lasts", async () => {
  const a = failed("stop-1");
  const { outbox, store } = serverFailing(new Set([a.id]), { kind: "retry", code: "network" });
  await outbox.load(USER);
  await outbox.enqueue(a);
  await settle(10 * 60_000);
  expect(store.rows[0].attempts).toBeGreaterThan(STUCK_AFTER);
  expect(isStuck(store.rows[0])).toBe(false);
});

test("Try again on a refused update sends it again", async () => {
  const a = failed("stop-1");
  const failing = new Set([a.id]);
  const { outbox, sentIds, store } = serverFailing(failing, { kind: "rejected", code: "validation_error" });
  await outbox.load(USER);
  await outbox.enqueue(a);
  await settle();
  expect(store.rows[0].status).toBe("needs_attention");
  failing.clear(); // e.g. the server was updated
  await outbox.retry(a.id);
  expect(sentIds).toEqual([a.id, a.id]);
  expect(store.rows).toEqual([]);
});

test("refused: needs attention, and blocks only the same stop", async () => {
  const { outbox, store, sentIds } = setup([
    { kind: "rejected", code: "stop_already_completed", serverStatus: "delivered" },
    { kind: "ok", body: {} },
  ]);
  await outbox.load(USER);
  const a = failed("stop-1");
  const again = failed("stop-1");
  const other = failed("stop-2");
  await outbox.enqueue(a);
  await outbox.enqueue(again);
  await outbox.enqueue(other);
  await settle(60_000);
  expect(sentIds).toEqual([a.id, other.id]); // `again` (same stop) waits behind `a`
  expect(store.rows.map((r) => [r.id, r.status, r.error, r.serverStatus])).toEqual([
    [a.id, "needs_attention", "stop_already_completed", "delivered"],
    [again.id, "queued", null, null],
  ]);

  await outbox.discard(a.id); // the driver read it
  await settle();
  expect(sentIds).toEqual([a.id, other.id, again.id]);
});

test("a refused Start blocks that route's stops, not other routes", async () => {
  const { outbox, sentIds } = setup([{ kind: "rejected", code: "route_withdrawn" }, { kind: "ok", body: {} }]);
  await outbox.load(USER);
  const s = started("route-1");
  const mine = failed("stop-1", "route-1");
  const elsewhere = failed("stop-9", "route-2");
  await outbox.enqueue(s);
  await outbox.enqueue(mine);
  await outbox.enqueue(elsewhere);
  await settle(60_000);
  expect(sentIds).toEqual([s.id, elsewhere.id]);
});

test("an expired login stops sending until signed in again", async () => {
  const { outbox, sentIds, store } = setup([{ kind: "signed_out" }, { kind: "ok", body: {} }]);
  await outbox.load(USER);
  const a = failed("stop-1");
  await outbox.enqueue(a);
  await settle(10 * 60_000);
  expect(sentIds).toEqual([a.id]);
  expect(store.rows).toHaveLength(1); // kept: nothing is lost

  await outbox.load(USER); // signed in again
  await outbox.retryNow();
  await settle();
  expect(sentIds).toEqual([a.id, a.id]);
  expect(store.rows).toEqual([]);
});

test("after a crash, a new outbox resends with the same clientActionId", async () => {
  const first = setup([{ kind: "retry", code: "network" }]);
  await first.outbox.load(USER);
  const a = failed("stop-1");
  await first.outbox.enqueue(a);
  await settle();
  first.outbox.stop(); // the app is killed

  const sentIds: string[] = [];
  const restarted = new Outbox({
    store: first.store,
    send: async (x) => {
      sentIds.push(x.id);
      return { kind: "ok", body: {} };
    },
  });
  await restarted.load(USER);
  await restarted.retryNow(); // app start: try now
  await settle();
  expect(sentIds).toEqual([a.id]);
});

test("back online: retryNow skips the rest of the backoff", async () => {
  const { outbox, sentIds } = setup([{ kind: "retry", code: "network" }, { kind: "ok", body: {} }]);
  await outbox.load(USER);
  await outbox.enqueue(failed("stop-1"));
  await settle(1_000);
  expect(sentIds).toHaveLength(1);
  await outbox.retryNow();
  await settle();
  expect(sentIds).toHaveLength(2);
});

test("idle: nothing sent and no timers while empty, or while waiting on attention", async () => {
  const { outbox, send } = setup([{ kind: "rejected", code: "route_not_started" }]);
  await outbox.load(USER);
  await settle(60_000);
  expect(send).not.toHaveBeenCalled();
  expect(jest.getTimerCount()).toBe(0);

  await outbox.enqueue(failed("stop-1"));
  await settle(60_000);
  expect(send).toHaveBeenCalledTimes(1);
  expect(jest.getTimerCount()).toBe(0);
});

test("only the signed-in driver's actions", async () => {
  const { outbox, store, sentIds } = setup();
  await store.add({ ...failed("stop-1"), userId: "someone-else", status: "queued", attempts: 0,
    nextAttemptAt: 0, error: null, serverStatus: null, createdAt: 0, photo: null }); // prettier-ignore
  await outbox.load(USER);
  await outbox.retryNow();
  await settle();
  expect(sentIds).toEqual([]);
  expect(outbox.list).toEqual([]);
});

test("the SQLite store: schema once, rows round-trip in order, updates bind parameters", async () => {
  const calls: { sql: string; params: unknown[] }[] = [];
  const table: Record<string, unknown>[] = [];
  const db: OutboxDb = {
    execAsync: async (sql) => void calls.push({ sql, params: [] }),
    runAsync: async (sql, ...params) => {
      calls.push({ sql, params });
      if (sql.startsWith("INSERT")) {
        const [id, user_id, kind, route_id, stop_id, body, status, attempts, next_attempt_at, error, server_status, created_at, photo] = params; // prettier-ignore
        table.push({ seq: table.length + 1, id, user_id, kind, route_id, stop_id, body, status, attempts, next_attempt_at, error, server_status, created_at, photo }); // prettier-ignore
      }
      return { lastInsertRowId: table.length };
    },
    getAllAsync: async <T,>() => table as T[],
  };
  const store = sqliteOutboxStore(async () => db);
  const a = failed("stop-1");
  const photo = { uri: "file:///data/pod/1.jpg", key: null };
  const saved = await store.add({ ...a, status: "queued", attempts: 0, nextAttemptAt: 0, error: null, serverStatus: null, createdAt: 5, photo }); // prettier-ignore
  expect(saved.seq).toBe(1);
  const [back] = await store.all(USER);
  expect(back).toMatchObject({ id: a.id, stopId: "stop-1", body: a.body, status: "queued", photo });
  await store.update(a.id, { attempts: 2, nextAttemptAt: 99, error: "network" });
  expect(calls.filter((c) => c.sql === OUTBOX_SCHEMA)).toHaveLength(1);
  // The photo column is added to tables made by earlier versions (an error if it's there: ignored).
  expect(calls.filter((c) => OUTBOX_MIGRATIONS.includes(c.sql))).toHaveLength(1);
  expect(calls.at(-1)).toEqual({
    sql: "UPDATE outbox SET attempts = ?, next_attempt_at = ?, error = ? WHERE id = ?",
    params: [2, 99, "network", a.id],
  });
  await store.update(a.id, { photo: { uri: photo.uri, key: "pod/k.jpg" } });
  expect(calls.at(-1)).toEqual({
    sql: "UPDATE outbox SET photo = ? WHERE id = ?",
    params: [JSON.stringify({ uri: photo.uri, key: "pod/k.jpg" }), a.id],
  });
});

test("an action leaving the outbox (sent or discarded) is reported, for deleting its photo", async () => {
  const removed: string[] = [];
  const store = memoryOutboxStore();
  const outbox = new Outbox({
    store,
    send: async (a) => (a.stopId === "stop-1" ? { kind: "ok", body: {} } : { kind: "rejected", code: "not_found" }),
    onRemoved: (a) => removed.push(a.id),
  });
  await outbox.load(USER);
  const sent = await outbox.enqueue({ ...failed("stop-1"), photo: { uri: "file:///a.jpg", key: null } });
  const refused = await outbox.enqueue(failed("stop-2"));
  await settle();
  expect(removed).toEqual([sent.id]);
  await outbox.discard(refused.id);
  expect(removed).toEqual([sent.id, refused.id]);
});
