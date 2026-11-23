/**
 * Delivery photos on the phone (#16): take one with the camera, shrink it to a JPEG of about
 * 1280px (well under the 1 MB upload limit), and keep it in the app's own storage, not the
 * cache, which Android may clear, until the delivery reaches the server. Then it's deleted.
 */
import { Directory, File, Paths, UploadType } from "expo-file-system";
import { ImageManipulator, SaveFormat } from "expo-image-manipulator";
import * as ImagePicker from "expo-image-picker";
import type { PhotoUpload } from "@routewise/shared";

export const PHOTO_MAX_EDGE = 1280;
export const PHOTO_MAX_BYTES = 1024 * 1024;
/** JPEG quality, tried in order until the file fits. */
const QUALITIES = [0.7, 0.5, 0.35];

export type CaptureResult =
  | { kind: "ok"; uri: string }
  | { kind: "cancelled" }
  | { kind: "denied" }
  | { kind: "failed" };

function podDir(): Directory {
  const dir = new Directory(Paths.document, "pod");
  if (!dir.exists) dir.create({ intermediates: true });
  return dir;
}

/** Camera -> compressed JPEG in the app's storage. Asks for the camera permission if needed. */
export async function capturePhoto(): Promise<CaptureResult> {
  try {
    const perm = await ImagePicker.requestCameraPermissionsAsync();
    if (!perm.granted) return { kind: "denied" };
    const shot = await ImagePicker.launchCameraAsync({ mediaTypes: ["images"], quality: 1, exif: false });
    if (shot.canceled || !shot.assets?.length) return { kind: "cancelled" };
    const asset = shot.assets[0];
    const landscape = (asset.width ?? 0) >= (asset.height ?? 0);
    const image = await ImageManipulator.manipulate(asset.uri)
      .resize(landscape ? { width: PHOTO_MAX_EDGE } : { height: PHOTO_MAX_EDGE })
      .renderAsync();
    for (const compress of QUALITIES) {
      const saved = await image.saveAsync({ compress, format: SaveFormat.JPEG });
      const out = new File(saved.uri);
      if ((out.size ?? 0) <= PHOTO_MAX_BYTES || compress === QUALITIES.at(-1)) {
        const kept = new File(podDir(), `${Date.now()}-${Math.random().toString(36).slice(2, 8)}.jpg`);
        out.moveSync(kept);
        deleteQuietly(asset.uri);
        return { kind: "ok", uri: kept.uri };
      }
      deleteQuietly(saved.uri);
    }
    return { kind: "failed" };
  } catch {
    return { kind: "failed" };
  }
}

export function photoExists(uri: string): boolean {
  try {
    return new File(uri).exists;
  } catch {
    return false;
  }
}

export function deletePhoto(uri: string): void {
  deleteQuietly(uri);
}

function deleteQuietly(uri: string): void {
  try {
    const f = new File(uri);
    if (f.exists) f.delete();
  } catch {
    // already gone
  }
}

/** Multipart POST to the presigned URL (its fields, then the file as `file`). */
export async function uploadPhoto(uri: string, up: PhotoUpload): Promise<number> {
  const res = await new File(uri).upload(up.url, {
    httpMethod: "POST",
    uploadType: UploadType.MULTIPART,
    fieldName: "file",
    mimeType: "image/jpeg",
    parameters: up.fields,
  });
  return res.status;
}
