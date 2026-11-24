/**
 * The outbox (#16): what the driver did, saved on the phone first and sent when it can be.
 *
 * - Every action gets a client UUID (`id`, sent as `clientActionId`) and is stored *before* the
 *   screen changes. The server keeps the first answer per ID, so a resend (after a crash, a lost
 *   reply) is always safe.
 * - Sent one at a time. Order is kept where it matters: a stop's updates go in the order they
 *   happened, and a route's stops only after its Start. Nothing else waits: an update that
 *   can't go yet (backing off, or refused) holds up only its own stop (a Start: its route),
 *   never other stops, another route, or a new day's route.
 * - No network, a 5xx or a 429: retried with backoff (5 s, 10 s, 20 s, … up to 5 min). After
 *   `STUCK_AFTER` failed tries for a reason other than no signal it's "stuck": still retried,
 *   but shown with its reason and a "Try again" button (`retry`). An expired login stops
 *   sending until the driver signs in again.
 * - Any other refusal marks the action "needs attention": shown with its reason, "Try again"
 *   (the cause may have been fixed) and "OK, remove it" (`discard`).
 * - Nothing runs while there's nothing to send: no polling, no timers.
 *
 * - End route (#60) waits for everything earlier on its route (its stops and its Start).
 *
 * - A delivery carries a photo kept in the app's storage (`photo.uri`) until the server has the
 *   delivery; `photo.key` is set once it's uploaded (see deliver.ts).
 *
 * Pure TypeScript over a `OutboxStore` (SQLite on the phone, memory in tests) and a `send`
 * function, so it can be tested with fake timers.
 */
import type { CompleteRouteRequest, CompleteStopRequest, StartRouteRequest } from "@routewise/shared";

export type ActionKind = "start_route" | "complete_stop" | "complete_route";

/** A delivery photo on the phone; `key` once it's in object storage. */
export type LocalPhoto = { uri: string; key: string | null };

export type OutboxAction = {
  /** The clientActionId. */
  id: string;
  /** Order of creation (store-assigned). */
  seq: number;
  userId: string;
  kind: ActionKind;
  routeId: string;
  stopId: string | null;
  body: StartRouteRequest | CompleteStopRequest | CompleteRouteRequest;
  photo: LocalPhoto | null;
  status: "queued" | "needs_attention";
  attempts: number;
  /** Phone clock, ms. 0: as soon as possible. */
  nextAttemptAt: number;
  /** The API's error code when it needs attention (or the last retry's). */
  error: string | null;
  /** The stop's status on the server, for `stop_already_completed`. */
  serverStatus: string | null;
  createdAt: number;
};

export type NewAction = Pick<OutboxAction, "id" | "userId" | "kind" | "routeId" | "stopId" | "body"> & {
  photo?: LocalPhoto | null;
};

export interface OutboxStore {
  all(userId: string): Promise<OutboxAction[]>;
  add(action: Omit<OutboxAction, "seq">): Promise<OutboxAction>;
  update(id: string, patch: Partial<OutboxAction>): Promise<void>;
  remove(id: string): Promise<void>;
}

export type SendResult =
  | { kind: "ok"; body: unknown }
  /** Try again later: no network, 5xx, 429. */
  | { kind: "retry"; code: string }
  /** The login ended: stop until the driver signs in again. */
  | { kind: "signed_out" }
  /** The server said no: the action needs the driver's (or dispatcher's) attention. */
  | { kind: "rejected"; code: string; serverStatus?: string | null };

export const BACKOFF_FIRST_MS = 5_000;
/** Failed tries (not for lack of signal) before an update shows as stuck. */
export const STUCK_AFTER = 3;

/** Still being retried, but failing for a reason the driver should see (not just no signal). */
export function isStuck(a: OutboxAction): boolean {
  return a.status === "queued" && a.attempts >= STUCK_AFTER && a.error !== "network";
}
export const BACKOFF_MAX_MS = 5 * 60_000;

/** 5 s, 10 s, 20 s, 40 s, … capped at 5 min. */
export function backoffMs(attempts: number): number {
  return Math.min(BACKOFF_FIRST_MS * 2 ** Math.max(0, attempts - 1), BACKOFF_MAX_MS);
}

export type OutboxOptions = {
  store: OutboxStore;
  send: (action: OutboxAction) => Promise<SendResult>;
  now?: () => number;
  /** Whenever the list of actions changes. */
  onChange?: (actions: OutboxAction[]) => void;
  /** After a run that sent at least one action (refresh today's route). */
  onSent?: (sent: { action: OutboxAction; body: unknown }[]) => void;
  /** An action left the outbox (the server has it, or the driver discarded it): delete its photo. */
  onRemoved?: (action: OutboxAction) => void;
};

function blockKey(a: Pick<OutboxAction, "kind" | "routeId" | "stopId">): string {
  if (a.kind === "start_route") return `route:${a.routeId}`;
  if (a.kind === "complete_route") return `end:${a.routeId}`;
  return `stop:${a.stopId}`;
}

export class Outbox {
  private userId: string | null = null;
  private actions: OutboxAction[] = [];
  private running = false;
  private again = false;
  private paused = false;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private readonly now: () => number;

  constructor(private readonly opts: OutboxOptions) {
    this.now = opts.now ?? Date.now;
  }

  /** The signed-in driver's actions, from the store (after a restart: still there). */
  async load(userId: string): Promise<void> {
    this.userId = userId;
    this.paused = false;
    await this.reload();
  }

  get list(): readonly OutboxAction[] {
    return this.actions;
  }

  /** Saved first; then the screen changes; then it's sent. */
  async enqueue(input: NewAction): Promise<OutboxAction> {
    const action = await this.opts.store.add({
      ...input,
      photo: input.photo ?? null,
      status: "queued",
      attempts: 0,
      nextAttemptAt: 0,
      error: null,
      serverStatus: null,
      createdAt: this.now(),
    });
    await this.reload();
    void this.flush();
    return action;
  }

  /** Drop an action that needs attention (the driver read why). */
  async discard(id: string): Promise<void> {
    const action = this.actions.find((a) => a.id === id);
    await this.opts.store.remove(id);
    if (action) this.opts.onRemoved?.(action);
    await this.reload();
    void this.flush();
  }

  /** "Try again" on one update: stuck, or refused (the cause may have been fixed). */
  async retry(id: string): Promise<void> {
    if (!this.actions.some((a) => a.id === id)) return;
    await this.opts.store.update(id, {
      status: "queued",
      attempts: 0,
      nextAttemptAt: 0,
      error: null,
      serverStatus: null,
    });
    this.paused = false;
    await this.reload();
    await this.flush();
  }

  /** Back online, back in the app, signed in again: send now, whatever the backoff said. */
  async retryNow(): Promise<void> {
    this.paused = false;
    for (const a of this.actions) {
      if (a.status === "queued" && a.nextAttemptAt > this.now()) {
        await this.opts.store.update(a.id, { nextAttemptAt: 0 });
      }
    }
    await this.reload();
    await this.flush();
  }

  stop(): void {
    if (this.timer) clearTimeout(this.timer);
    this.timer = null;
    this.userId = null;
    this.actions = [];
  }

  async flush(): Promise<void> {
    if (!this.userId || this.paused) return;
    if (this.running) {
      this.again = true;
      return;
    }
    this.running = true;
    const sent: { action: OutboxAction; body: unknown }[] = [];
    try {
      for (;;) {
        const { next, wakeAt } = this.nextSendable();
        if (!next) {
          if (wakeAt !== null) this.schedule(Math.max(0, wakeAt - this.now()));
          break;
        }
        const result = await this.opts.send(next);
        if (result.kind === "ok") {
          await this.opts.store.remove(next.id);
          sent.push({ action: next, body: result.body });
          this.opts.onRemoved?.(next);
        } else if (result.kind === "retry") {
          const attempts = next.attempts + 1;
          await this.opts.store.update(next.id, {
            attempts,
            nextAttemptAt: this.now() + backoffMs(attempts),
            error: result.code,
          });
        } else if (result.kind === "signed_out") {
          this.paused = true;
        } else {
          await this.opts.store.update(next.id, {
            status: "needs_attention",
            error: result.code,
            serverStatus: result.serverStatus ?? null,
          });
        }
        await this.reload();
        if (this.paused) break;
      }
    } finally {
      this.running = false;
      if (sent.length) this.opts.onSent?.(sent);
      if (this.again) {
        this.again = false;
        void this.flush();
      }
    }
  }

  /**
   * The first action that may go now: queued, due, and with nothing earlier still unsent for
   * its stop (or, for a stop, its route's Start; for an End, anything on its route). Otherwise
   * when to look again (the earliest backoff among the ones that would be next), or null.
   */
  private nextSendable(): { next: OutboxAction | null; wakeAt: number | null } {
    const held = new Set<string>();
    const busyRoutes = new Set<string>();
    const now = this.now();
    let wakeAt: number | null = null;
    for (const a of this.actions) {
      const own = blockKey(a);
      const waitsOnEarlier =
        held.has(own) ||
        (a.kind === "complete_stop" && held.has(`route:${a.routeId}`)) ||
        (a.kind === "complete_route" && busyRoutes.has(a.routeId));
      if (!waitsOnEarlier && a.status === "queued") {
        if (a.nextAttemptAt <= now) return { next: a, wakeAt: null };
        wakeAt = wakeAt === null ? a.nextAttemptAt : Math.min(wakeAt, a.nextAttemptAt);
      }
      held.add(own); // later updates of this stop (or route) wait for this one
      busyRoutes.add(a.routeId);
    }
    return { next: null, wakeAt };
  }

  private schedule(ms: number): void {
    if (this.timer) clearTimeout(this.timer);
    this.timer = setTimeout(() => {
      this.timer = null;
      void this.flush();
    }, ms);
  }

  private async reload(): Promise<void> {
    if (!this.userId) return;
    this.actions = await this.opts.store.all(this.userId);
    this.opts.onChange?.(this.actions);
  }
}
