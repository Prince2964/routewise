"use client";

import "maplibre-gl/dist/maplibre-gl.css";

import type { LatLng } from "@routewise/shared";
import { useEffect, useRef, useState } from "react";

import { MAP_STYLE } from "@/components/orders/pin-map";
import { loadMapLibre } from "@/lib/maplibre";

/** The customer's pin and, while they're next, the van. Fits both in view. */
export function TrackMap({ destination, van }: { destination: LatLng; van: LatLng | null }) {
  const box = useRef<HTMLDivElement>(null);
  const map = useRef<import("maplibre-gl").Map | null>(null);
  const vanMarker = useRef<import("maplibre-gl").Marker | null>(null);
  const lib = useRef<typeof import("maplibre-gl") | null>(null);
  const [failed, setFailed] = useState(false);
  const [ready, setReady] = useState(false);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const maplibre = await loadMapLibre();
        if (cancelled || !box.current) return;
        lib.current = maplibre;
        const m = new maplibre.Map({
          container: box.current,
          style: MAP_STYLE,
          center: [destination.lng, destination.lat],
          zoom: 14,
          attributionControl: { compact: true },
        });
        const home = document.createElement("div");
        home.className = "size-5 rounded-full border-[3px] border-white bg-brand shadow-panel";
        home.setAttribute("aria-hidden", "true");
        new maplibre.Marker({ element: home }).setLngLat([destination.lng, destination.lat]).addTo(m);
        map.current = m;
        setReady(true);
      } catch {
        setFailed(true);
      }
    })();
    return () => {
      cancelled = true;
      map.current?.remove();
      map.current = null;
      vanMarker.current = null;
    };
    // The destination doesn't change for a link.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // The van moves with each refresh; it disappears once this stop isn't next.
  useEffect(() => {
    const m = map.current;
    const maplibre = lib.current;
    if (!ready || !m || !maplibre) return;
    if (!van) {
      vanMarker.current?.remove();
      vanMarker.current = null;
      return;
    }
    if (!vanMarker.current) {
      const el = document.createElement("div");
      el.className =
        "flex size-8 items-center justify-center rounded-full border-2 border-white bg-foreground text-white shadow-panel";
      el.setAttribute("data-testid", "van-marker");
      el.setAttribute("aria-hidden", "true");
      el.innerHTML =
        '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2"><path d="M14 18V6a2 2 0 0 0-2-2H4a2 2 0 0 0-2 2v11a1 1 0 0 0 1 1h2"/><path d="M15 18H9"/><path d="M19 18h2a1 1 0 0 0 1-1v-3.65a1 1 0 0 0-.22-.624l-3.48-4.35A1 1 0 0 0 17.52 8H14"/><circle cx="17" cy="18" r="2"/><circle cx="7" cy="18" r="2"/></svg>';
      vanMarker.current = new maplibre.Marker({ element: el }).setLngLat([van.lng, van.lat]).addTo(m);
    } else {
      vanMarker.current.setLngLat([van.lng, van.lat]);
    }
    const bounds = new maplibre.LngLatBounds(
      [destination.lng, destination.lat],
      [destination.lng, destination.lat],
    ).extend([van.lng, van.lat]);
    m.fitBounds(bounds, { padding: 60, maxZoom: 15, duration: 600 });
  }, [ready, van?.lat, van?.lng, destination.lat, destination.lng]);

  return failed ? null : (
    <div
      ref={box}
      role="img"
      aria-label={van ? "Map: your address and the van" : "Map: your address"}
      className="h-64 w-full overflow-hidden rounded-xl bg-map-land sm:h-80"
    />
  );
}
