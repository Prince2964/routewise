// MapLibre GL, loaded lazily in the browser. MapLibre 6 looks for its web worker next to its own
// module (./maplibre-gl-worker.mjs), which isn't where the bundler puts chunks: point it at the
// worker file the bundler emits from the package instead.
let loading: Promise<typeof import("maplibre-gl")> | null = null;

export function loadMapLibre(): Promise<typeof import("maplibre-gl")> {
  loading ??= import("maplibre-gl").then((maplibre) => {
    maplibre.setWorkerUrl(
      new URL("../node_modules/maplibre-gl/dist/maplibre-gl-worker.mjs", import.meta.url).href,
    );
    return maplibre;
  });
  return loading;
}
