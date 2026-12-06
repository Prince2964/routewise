// #81: capturePhoto() with the camera, the image manipulator and the file system faked: which
// edge is resized, the quality loop, where the kept file goes, and every way it can end.
import * as ImagePicker from "expo-image-picker";

import { PHOTO_MAX_BYTES, PHOTO_MAX_EDGE, capturePhoto } from "./photos";

// A fake file system: files are paths with a size; Directory/File/Paths mirror expo-file-system.
const mockFs = {
  files: new Map<string, number>(),
  dirs: new Set<string>(),
  deleted: [] as string[],
};

jest.mock("expo-file-system", () => {
  const join = (...parts: (string | { uri: string })[]) =>
    parts.map((p) => (typeof p === "string" ? p : p.uri).replace(/\/$/, "")).join("/");
  class Directory {
    uri: string;
    constructor(...parts: (string | { uri: string })[]) {
      this.uri = join(...parts);
    }
    get exists() {
      return mockFs.dirs.has(this.uri);
    }
    create() {
      mockFs.dirs.add(this.uri);
    }
  }
  class File {
    uri: string;
    constructor(...parts: (string | { uri: string })[]) {
      this.uri = join(...parts);
    }
    get exists() {
      return mockFs.files.has(this.uri);
    }
    get size() {
      return mockFs.files.get(this.uri) ?? null;
    }
    delete() {
      mockFs.files.delete(this.uri);
      mockFs.deleted.push(this.uri);
    }
    moveSync(to: { uri: string }) {
      const size = mockFs.files.get(this.uri);
      if (size === undefined) throw new Error(`no such file: ${this.uri}`);
      mockFs.files.delete(this.uri);
      mockFs.files.set(to.uri, size);
      this.uri = to.uri;
    }
  }
  return {
    Directory,
    File,
    Paths: { document: { uri: "file:///data/app/files" }, cache: { uri: "file:///data/app/cache" } },
    UploadType: { MULTIPART: 1 },
  };
});

// Each save writes the next size from `sizes` (bytes) to a new cache file.
const mockManip = { resize: jest.fn(), sizes: [] as number[], saves: [] as number[] };
jest.mock("expo-image-manipulator", () => ({
  SaveFormat: { JPEG: "jpeg" },
  ImageManipulator: {
    manipulate: jest.fn(() => {
      const ctx = {
        resize: (size: object) => {
          mockManip.resize(size);
          return ctx;
        },
        renderAsync: async () => ({
          saveAsync: async ({ compress }: { compress: number }) => {
            mockManip.saves.push(compress);
            const uri = `file:///data/app/cache/ImageManipulator/${mockManip.saves.length}.jpg`;
            mockFs.files.set(uri, mockManip.sizes[mockManip.saves.length - 1] ?? 100_000);
            return { uri, width: 1280, height: 960 };
          },
        }),
      };
      return ctx;
    }),
  },
}));

jest.mock("expo-image-picker", () => ({
  requestCameraPermissionsAsync: jest.fn(),
  launchCameraAsync: jest.fn(),
}));

const picker = ImagePicker as jest.Mocked<typeof ImagePicker>;
const ORIGINAL = "file:///data/app/cache/Camera/original.jpg";

function shoot(width: number, height: number) {
  mockFs.files.set(ORIGINAL, 4_000_000);
  picker.requestCameraPermissionsAsync.mockResolvedValue({ granted: true } as never);
  picker.launchCameraAsync.mockResolvedValue({ canceled: false, assets: [{ uri: ORIGINAL, width, height }] } as never);
}

beforeEach(() => {
  mockFs.files.clear();
  mockFs.dirs.clear();
  mockFs.deleted = [];
  mockManip.resize.mockReset();
  mockManip.sizes = [];
  mockManip.saves = [];
  picker.requestCameraPermissionsAsync.mockReset();
  picker.launchCameraAsync.mockReset();
});

describe("capturePhoto", () => {
  it("landscape is resized by its width, portrait by its height", async () => {
    shoot(4000, 3000);
    expect((await capturePhoto()).kind).toBe("ok");
    expect(mockManip.resize).toHaveBeenLastCalledWith({ width: PHOTO_MAX_EDGE });

    shoot(3000, 4000);
    expect((await capturePhoto()).kind).toBe("ok");
    expect(mockManip.resize).toHaveBeenLastCalledWith({ height: PHOTO_MAX_EDGE });
  });

  it("keeps the first quality that fits, in the app's documents, and deletes the rest", async () => {
    shoot(4000, 3000);
    mockManip.sizes = [PHOTO_MAX_BYTES + 1, PHOTO_MAX_BYTES, 10];
    const res = await capturePhoto();
    expect(res.kind).toBe("ok");
    expect(mockManip.saves).toEqual([0.7, 0.5]); // stopped at the first that fits
    const uri = (res as { uri: string }).uri;
    expect(uri).toMatch(/^file:\/\/\/data\/app\/files\/pod\/[^/]+\.jpg$/);
    expect(uri).not.toContain("/cache/");
    expect(mockFs.files.get(uri)).toBe(PHOTO_MAX_BYTES);
    // The too-big save and the camera's original are gone; only the kept photo remains.
    expect(mockFs.deleted).toEqual(["file:///data/app/cache/ImageManipulator/1.jpg", ORIGINAL]);
    expect([...mockFs.files.keys()]).toEqual([uri]);
    expect(mockFs.dirs.has("file:///data/app/files/pod")).toBe(true);
  });

  it("nothing fits: the last quality is kept anyway (the server's limit is the backstop)", async () => {
    shoot(4000, 3000);
    mockManip.sizes = [3_000_000, 2_000_000, 1_500_000];
    const res = await capturePhoto();
    expect(res.kind).toBe("ok");
    expect(mockManip.saves).toEqual([0.7, 0.5, 0.35]);
    expect(mockFs.files.get((res as { uri: string }).uri)).toBe(1_500_000);
    expect(mockFs.files.size).toBe(1);
  });

  it("two photos never share a file", async () => {
    shoot(4000, 3000);
    const a = (await capturePhoto()) as { uri: string };
    shoot(4000, 3000);
    const b = (await capturePhoto()) as { uri: string };
    expect(a.uri).not.toBe(b.uri);
    expect(mockFs.files.has(a.uri) && mockFs.files.has(b.uri)).toBe(true);
  });

  it("permission denied, a cancelled camera, and an error", async () => {
    picker.requestCameraPermissionsAsync.mockResolvedValue({ granted: false } as never);
    expect(await capturePhoto()).toEqual({ kind: "denied" });
    expect(picker.launchCameraAsync).not.toHaveBeenCalled();

    picker.requestCameraPermissionsAsync.mockResolvedValue({ granted: true } as never);
    picker.launchCameraAsync.mockResolvedValue({ canceled: true, assets: null } as never);
    expect(await capturePhoto()).toEqual({ kind: "cancelled" });

    picker.launchCameraAsync.mockRejectedValue(new Error("camera busy"));
    expect(await capturePhoto()).toEqual({ kind: "failed" });
  });
});
