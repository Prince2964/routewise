"use client";

import "maplibre-gl/dist/maplibre-gl.css";

import { useEffect, useRef, useState } from "react";

import { loadMapLibre } from "@/lib/maplibre";

import type { LatLngValue } from "@/lib/latlng";

// OpenFreeMap: free vector tiles, no key. The production tile source is decided in #20.
export const MAP_STYLE = "https://tiles.openfreemap.org/styles/positron";

/**
 * A small map with one draggable pin (and, for context, the pincode's centroid as a dashed
 * ring). MapLibre loads lazily, in the browser only. If the map can't start (no WebGL, tiles
 * blocked), it says so; the coordinates field next to it still works.
 */
export function PinMap({
  pin,
  centroid,
  attribution,
  onMove,
}: {
  pin: LatLngValue;
  centroid?: LatLngValue | null;
  /** Credit for whoever placed the pin, e.g. "Geocoding: Mappls". */
  attribution?: string;
  onMove: (p: LatLngValue) => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const marker = useRef<import("maplibre-gl").Marker | null>(null);
  const onMoveRef = useRef(onMove);
  onMoveRef.current = onMove;
  const [failed, setFailed] = useState(false);

  // Create the map once.
  useEffect(() => {
    let map: import("maplibre-gl").Map | null = null;
    let cancelled = false;
    (async () => {
      try {
        const maplibre = await loadMapLibre();
        if (cancelled || !box.current) return;
        map = new maplibre.Map({
          container: box.current,
          style: MAP_STYLE,
          center: [pin.lng, pin.lat],
          zoom: 15,
          attributionControl: { compact: true, customAttribution: attribution ?? "" },
        });
        map.addControl(new maplibre.NavigationControl({ showCompass: false }), "top-right");
        if (centroid) {
          const ring = document.createElement("div");
          ring.className = "size-10 rounded-full border-2 border-dashed border-brand/60";
          ring.setAttribute("aria-hidden", "true");
          new maplibre.Marker({ element: ring }).setLngLat([centroid.lng, centroid.lat]).addTo(map);
        }
        const m = new maplibre.Marker({ color: "#0F766E", draggable: true })
          .setLngLat([pin.lng, pin.lat])
          .addTo(map);
        m.getElement().setAttribute("data-testid", "pin-marker");
        m.getElement().setAttribute("aria-label", "Pin: drag to move");
        m.on("dragend", () => {
          const p = m.getLngLat();
          onMoveRef.current({ lat: Number(p.lat.toFixed(6)), lng: Number(p.lng.toFixed(6)) });
        });
        marker.current = m;
      } catch {
        setFailed(true);
      }
    })();
    return () => {
      cancelled = true;
      map?.remove();
      marker.current = null;
    };
    // The map is created once per address; pin changes are applied below.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Keep the marker where the form says (typed coordinates).
  useEffect(() => {
    marker.current?.setLngLat([pin.lng, pin.lat]);
  }, [pin.lat, pin.lng]);

  return failed ? (
    <div className="flex h-56 items-center justify-center rounded-lg bg-map-land px-4 text-center text-sm text-muted-foreground">
      The map couldn&apos;t load. Enter the coordinates below instead.
    </div>
  ) : (
    <div
      ref={box}
      role="application"
      aria-label="Map: drag the pin to the delivery location"
      className="h-56 overflow-hidden rounded-lg bg-map-land"
      data-testid="pin-map"
    />
  );
}
