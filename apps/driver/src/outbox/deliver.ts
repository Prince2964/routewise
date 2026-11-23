/**
 * Sending a delivery (#16): the photo first, then the delivery that names it.
 *
 * 1. No `photo.key` yet: ask the API for an upload (`/photo-upload`: one key, JPEG, 1 MB,
 *    10 minutes), send the file straight to object storage, and save the key on the action.
 *    A fresh upload link every time, so one that expired while offline never matters.
 * 2. Complete the stop with `photoKey`. If the server says `photo_missing` (the upload was
 *    lost), forget the key and try again later: the next attempt uploads it again.
 *
 * The photo stays on the phone until the server has accepted the delivery (it checks the photo
 * is in storage); the outbox deletes it then (`onRemoved`). Pure: the API, the upload and the
 * store are passed in, so it's tested without a phone.
 */
import type { CompleteStopRequest, PhotoUpload } from "@routewise/shared";

import type { LocalPhoto, OutboxAction, SendResult } from "./outbox";

export type DeliverDeps = {
  /** POST to the API (throws ApiRequestError); `classify` turns failures into SendResults. */
  post: (path: string, body: unknown) => Promise<unknown>;
  classify: (e: unknown) => SendResult;
  /** Send the file to the presigned URL: the storage's HTTP status. Throws when offline. */
  upload: (uri: string, up: PhotoUpload) => Promise<number>;
  /** Whether the photo is still on the phone. */
  exists: (uri: string) => boolean;
  /** Save the uploaded key on the action, so a retry doesn't upload again. */
  savePhoto: (actionId: string, photo: LocalPhoto) => Promise<void>;
};

export async function sendDelivery(a: OutboxAction, deps: DeliverDeps): Promise<SendResult> {
  const path = `/v1/driver/stops/${a.stopId}/complete`;
  const photo = a.photo;
  if (!photo) return send(deps, path, a.body);

  let key = photo.key;
  if (!key) {
    if (!deps.exists(photo.uri)) return { kind: "rejected", code: "photo_lost" };
    let up: PhotoUpload;
    try {
      up = (await deps.post(`/v1/driver/stops/${a.stopId}/photo-upload`, {})) as PhotoUpload;
    } catch (e) {
      return deps.classify(e);
    }
    let status: number;
    try {
      status = await deps.upload(photo.uri, up);
    } catch {
      return { kind: "retry", code: "network" };
    }
    if (status >= 500 || status === 429) return { kind: "retry", code: "upload_failed" };
    if (status >= 300) return { kind: "rejected", code: "upload_refused" };
    key = up.key;
    await deps.savePhoto(a.id, { uri: photo.uri, key });
  }

  const result = await send(deps, path, { ...(a.body as CompleteStopRequest), photoKey: key });
  if (result.kind === "rejected" && result.code === "photo_missing") {
    await deps.savePhoto(a.id, { uri: photo.uri, key: null });
    return { kind: "retry", code: "photo_missing" };
  }
  return result;
}

async function send(deps: DeliverDeps, path: string, body: unknown): Promise<SendResult> {
  try {
    return { kind: "ok", body: await deps.post(path, body) };
  } catch (e) {
    return deps.classify(e);
  }
}
