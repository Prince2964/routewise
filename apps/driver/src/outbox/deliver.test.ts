import type { PhotoUpload } from "@routewise/shared";

import { ApiRequestError } from "../api/client";
import { sendDelivery, type DeliverDeps } from "./deliver";
import type { LocalPhoto, OutboxAction } from "./outbox";
import { classify } from "./OutboxProvider";

const UP: PhotoUpload = {
  key: "pod/org/stop-1/abc.jpg",
  url: "http://10.0.0.5:8333/routewise-pod",
  fields: { key: "pod/org/stop-1/abc.jpg", policy: "p" },
  expiresAt: "2026-11-23T12:10:00Z",
  maxBytes: 1048576,
};

function delivery(photo: LocalPhoto | null): OutboxAction {
  return {
    id: "a1", seq: 1, userId: "u", kind: "complete_stop", routeId: "r", stopId: "stop-1",
    body: { clientActionId: "a1", outcome: "delivered", codCollectedPaise: 49900 },
    photo, status: "queued", attempts: 0, nextAttemptAt: 0, error: null, serverStatus: null, createdAt: 0,
  }; // prettier-ignore
}

function fake(over: Partial<DeliverDeps> & { answers?: Record<string, unknown[]> } = {}) {
  const calls: { path: string; body: unknown }[] = [];
  const uploads: string[] = [];
  const saved: LocalPhoto[] = [];
  const answers = over.answers ?? {};
  const deps: DeliverDeps = {
    post: async (path, body) => {
      calls.push({ path, body });
      const queue = answers[path.split("/").at(-1)!];
      const next = queue?.length ? queue.shift() : path.endsWith("photo-upload") ? UP : { status: "delivered" };
      if (next instanceof Error) throw next;
      return next;
    },
    classify,
    upload: async (uri) => {
      uploads.push(uri);
      return 204;
    },
    exists: () => true,
    savePhoto: async (_id, p) => void saved.push(p),
    ...over,
  };
  return { deps, calls, uploads, saved };
}

const apiError = (status: number, code: string) => new ApiRequestError(status, code, code);

test("uploads the photo, saves its key, then completes the stop naming it", async () => {
  const f = fake();
  const res = await sendDelivery(delivery({ uri: "file:///p.jpg", key: null }), f.deps);
  expect(res.kind).toBe("ok");
  expect(f.calls.map((c) => c.path)).toEqual([
    "/v1/driver/stops/stop-1/photo-upload",
    "/v1/driver/stops/stop-1/complete",
  ]);
  expect(f.uploads).toEqual(["file:///p.jpg"]);
  expect(f.saved).toEqual([{ uri: "file:///p.jpg", key: UP.key }]);
  expect(f.calls[1].body).toEqual({
    clientActionId: "a1", outcome: "delivered", codCollectedPaise: 49900, photoKey: UP.key,
  }); // prettier-ignore
});

test("an already uploaded photo isn't uploaded again", async () => {
  const f = fake();
  await sendDelivery(delivery({ uri: "file:///p.jpg", key: "pod/k.jpg" }), f.deps);
  expect(f.uploads).toEqual([]);
  expect(f.calls.map((c) => c.path)).toEqual(["/v1/driver/stops/stop-1/complete"]);
  expect((f.calls[0].body as { photoKey: string }).photoKey).toBe("pod/k.jpg");
});

test("offline during the upload: retried later, the stop isn't completed", async () => {
  const f = fake({
    upload: async () => {
      throw new Error("Network request failed");
    },
  });
  expect(await sendDelivery(delivery({ uri: "file:///p.jpg", key: null }), f.deps)).toEqual({
    kind: "retry",
    code: "network",
  });
  expect(f.calls.map((c) => c.path)).toEqual(["/v1/driver/stops/stop-1/photo-upload"]);
  expect(f.saved).toEqual([]);
});

test("no signal for the upload link either: retried", async () => {
  const f = fake({ answers: { "photo-upload": [apiError(0, "network")] } });
  const res = await sendDelivery(delivery({ uri: "file:///p.jpg", key: null }), f.deps);
  expect(res.kind).toBe("retry");
});

test.each([
  [503, "retry"],
  [403, "rejected"],
])("storage answering %i: %s", async (status, kind) => {
  const f = fake({ upload: async () => status });
  const res = await sendDelivery(delivery({ uri: "file:///p.jpg", key: null }), f.deps);
  expect(res.kind).toBe(kind);
  expect(f.saved).toEqual([]);
});

test("the server lost the photo: forget the key and retry (the next attempt uploads again)", async () => {
  const f = fake({ answers: { complete: [apiError(409, "photo_missing")] } });
  const res = await sendDelivery(delivery({ uri: "file:///p.jpg", key: "pod/k.jpg" }), f.deps);
  expect(res).toEqual({ kind: "retry", code: "photo_missing" });
  expect(f.saved).toEqual([{ uri: "file:///p.jpg", key: null }]);
});

test("the photo is gone from the phone: needs attention", async () => {
  const f = fake({ exists: () => false });
  const res = await sendDelivery(delivery({ uri: "file:///p.jpg", key: null }), f.deps);
  expect(res).toEqual({ kind: "rejected", code: "photo_lost" });
  expect(f.calls).toEqual([]);
});

test("a stop already completed elsewhere: needs attention with its status", async () => {
  const done = new ApiRequestError(409, "stop_already_completed", "x", null, null, [
    { loc: ["path", "stopId"], message: "already failed", type: "stop_already_completed", status: "failed" },
  ]);
  const f = fake({ answers: { "photo-upload": [done] } });
  expect(await sendDelivery(delivery({ uri: "file:///p.jpg", key: null }), f.deps)).toEqual({
    kind: "rejected",
    code: "stop_already_completed",
    serverStatus: "failed",
  });
});

test("a failed delivery (no photo) is sent as it is", async () => {
  const f = fake();
  const a = { ...delivery(null), body: { clientActionId: "a1", outcome: "failed" as const, failureReason: "refused" as const } };
  expect((await sendDelivery(a, f.deps)).kind).toBe("ok");
  expect(f.calls).toEqual([{ path: "/v1/driver/stops/stop-1/complete", body: a.body }]);
});
