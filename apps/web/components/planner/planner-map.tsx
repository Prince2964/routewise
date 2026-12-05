"use client";

import "maplibre-gl/dist/maplibre-gl.css";

import { MAP, routeStyle, STATUS, type LatLng, type UnservedOrder } from "@routewise/shared";
import { useEffect, useMemo, useRef, useState } from "react";

import { MAP_STYLE } from "@/components/orders/pin-map";
import { GLIDE_MS, glide } from "@/lib/live";
import { loadMapLibre } from "@/lib/maplibre";
import { type NumberedRoute, pinStatus } from "@/lib/planner";
import { decodePolyline } from "@/lib/polyline";
import { groupLabel, groupStops } from "@/lib/stop-groups";

type MapLibre = typeof import("maplibre-gl");
type LMap = import("maplibre-gl").Map;
type Marker = import("maplibre-gl").Marker;

// If the tile style can't load (offline, blocked), routes still draw on plain land.
const BLANK_STYLE = {
  version: 8 as const,
  sources: {},
  layers: [{ id: "land", type: "background" as const, paint: { "background-color": MAP.land } }],
};

const ROUTE_LAYERS = ["route-line", "route-line-dashed"];

/** Panels over the map, marked data-map-avoid="left|right|top|bottom": fit routes beside them. */
function panelPadding(box: HTMLElement) {
  const area = box.getBoundingClientRect();
  const pad = { top: 24, right: 24, bottom: 24, left: 24 };
  for (const el of document.querySelectorAll<HTMLElement>("[data-map-avoid]")) {
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height) continue;
    const side = el.dataset.mapAvoid as keyof typeof pad;
    const gap = 24;
    if (side === "left") pad.left = Math.max(pad.left, r.right - area.left + gap);
    if (side === "right") pad.right = Math.max(pad.right, area.right - r.left + gap);
    if (side === "top") pad.top = Math.max(pad.top, r.bottom - area.top + gap);
    if (side === "bottom") pad.bottom = Math.max(pad.bottom, area.bottom - r.top + gap);
  }
  // Never pad the map away entirely (small windows).
  const w = area.width - pad.left - pad.right;
  const h = area.height - pad.top - pad.bottom;
  if (w < 120) pad.left = pad.right = 24;
  if (h < 120) pad.top = pad.bottom = 24;
  return pad;
}

function routeFeatures(routes: NumberedRoute[], depot: LatLng, selectedId: string | null) {
  return {
    type: "FeatureCollection" as const,
    features: routes.map(({ n, route }) => {
      let coords: [number, number][] = [];
      try {
        coords = route.path ? decodePolyline(route.path).map(([lat, lng]) => [lng, lat]) : [];
      } catch {
        coords = [];
      }
      if (coords.length < 2) {
        // No stored path: straight lines through the stops.
        const pts = [depot, ...route.stops.flatMap((s) => (s.location ? [s.location] : [])), depot];
        coords = pts.map((p) => [p.lng, p.lat]);
      }
      const style = routeStyle(n);
      return {
        type: "Feature" as const,
        properties: {
          id: route.id,
          color: style.color,
          dashed: style.dashed || route.pathSource === "straight",
          selected: route.id === selectedId,
          dim: selectedId !== null && route.id !== selectedId,
        },
        geometry: { type: "LineString" as const, coordinates: coords },
      };
    }),
  };
}

function stopFeatures(routes: NumberedRoute[], selectedId: string | null) {
  return {
    type: "FeatureCollection" as const,
    features: routes.flatMap(({ n, route }) =>
      route.id === selectedId
        ? [] // drawn as numbered markers
        : route.stops.flatMap((s) =>
            s.location
              ? [
                  {
                    type: "Feature" as const,
                    properties: {
                      color: routeStyle(n).color,
                      dim: selectedId !== null,
                      // What the driver recorded (#71): green delivered, red failed.
                      outline:
                        s.status === "delivered"
                          ? STATUS.on_time.fg
                          : s.status === "failed"
                            ? STATUS.failed.fg
                            : MAP.road,
                    },
                    geometry: { type: "Point" as const, coordinates: [s.location.lng, s.location.lat] },
                  },
                ]
              : [],
          ),
    ),
  };
}

function unservedFeatures(unserved: UnservedOrder[]) {
  return {
    type: "FeatureCollection" as const,
    features: unserved.flatMap((u) =>
      u.location
        ? [
            {
              type: "Feature" as const,
              properties: { ref: u.externalRef },
              geometry: { type: "Point" as const, coordinates: [u.location.lng, u.location.lat] },
            },
          ]
        : [],
    ),
  };
}

function setData(map: LMap, id: string, data: unknown) {
  const src = map.getSource(id) as import("maplibre-gl").GeoJSONSource | undefined;
  src?.setData(data as Parameters<import("maplibre-gl").GeoJSONSource["setData"]>[0]);
}

/** A van on the live map (#17): where its driver last was, in its route's colour. */
export type VanMarker = {
  /** The driver's id: a van keeps its marker as it moves. */
  id: string;
  location: LatLng;
  /** "R2"; the route's colours. */
  label: string;
  color: string;
  onColor: string;
  /** No ping for a while: drawn grey. */
  stale: boolean;
  /** "R2 · Suresh Yadav · seen 2 min ago" (tooltip). */
  title: string;
};

type Van = { marker: Marker; el: HTMLElement; at: LatLng; frame: number | null };

function styleVan(el: HTMLElement, v: VanMarker) {
  el.textContent = v.label;
  el.title = v.title;
  // Stale: the grey of a finished status pill (readable, clearly not live).
  el.style.backgroundColor = v.stale ? STATUS.completed.bg : v.color;
  el.style.color = v.stale ? STATUS.completed.fg : v.onColor;
  el.dataset.stale = String(v.stale);
}

export function PlannerMap({
  routes,
  selectedId,
  depot,
  unserved,
  onSelect,
  vans,
  focus,
}: {
  routes: NumberedRoute[];
  selectedId: string | null;
  depot: { name: string; location: LatLng };
  unserved: UnservedOrder[];
  onSelect: (routeId: string) => void;
  /** Live Ops: the vans, gliding to each new position. */
  vans?: VanMarker[];
  /**
   * Live Ops: show these points (one: fly to it; more: fit them all). Each new object is a new
   * request, so asking for the same van twice flies there again.
   */
  focus?: { points: LatLng[] } | null;
}) {
  const box = useRef<HTMLDivElement>(null);
  const mapRef = useRef<LMap | null>(null);
  const libRef = useRef<MapLibre | null>(null);
  const markers = useRef<Marker[]>([]);
  const vanMarkers = useRef(new Map<string, Van>());
  const onSelectRef = useRef(onSelect);
  onSelectRef.current = onSelect;
  const [ready, setReady] = useState(false);
  const [failed, setFailed] = useState(false);

  // Create the map once.
  useEffect(() => {
    let map: LMap | null = null;
    let cancelled = false;
    (async () => {
      try {
        const maplibre = await loadMapLibre();
        if (cancelled || !box.current) return;
        libRef.current = maplibre;
        map = new maplibre.Map({
          container: box.current,
          style: MAP_STYLE,
          center: [depot.location.lng, depot.location.lat],
          zoom: 10,
          attributionControl: { compact: true },
        });
        mapRef.current = map;
        let styled = false;
        map.on("error", () => {
          if (!styled && map) {
            styled = true; // fall back once
            map.setStyle(BLANK_STYLE);
          }
        });
        map.on("style.load", () => {
          styled = true;
          if (map) addLayers(map);
          setReady(false);
          setReady(true);
        });
      } catch {
        setFailed(true);
      }
    })();
    return () => {
      cancelled = true;
      for (const m of markers.current) m.remove();
      markers.current = [];
      for (const v of vanMarkers.current.values()) {
        if (v.frame !== null) cancelAnimationFrame(v.frame);
        v.marker.remove();
      }
      vanMarkers.current.clear();
      map?.remove();
      mapRef.current = null;
    };
    // Created once; data changes are applied below.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  function addLayers(map: LMap) {
    const layers = map.getStyle().layers ?? [];
    // Labels stay readable: white halo, and route lines go below every label layer.
    const firstSymbol = layers.find((l) => l.type === "symbol")?.id;
    for (const l of layers) {
      if (l.type !== "symbol") continue;
      try {
        map.setPaintProperty(l.id, "text-halo-color", MAP.road);
        map.setPaintProperty(l.id, "text-halo-width", 2);
      } catch {
        // icon-only layers have no text paint
      }
    }
    const empty = { type: "FeatureCollection" as const, features: [] };
    map.addSource("routes", { type: "geojson", data: empty });
    map.addSource("stops", { type: "geojson", data: empty });
    map.addSource("unserved", { type: "geojson", data: empty });
    const opacity = ["case", ["get", "dim"], 0.3, 1] as unknown as number;
    const width = ["case", ["get", "selected"], 6, 4] as unknown as number;
    map.addLayer(
      {
        id: "route-casing",
        type: "line",
        source: "routes",
        layout: { "line-join": "round", "line-cap": "round" },
        paint: {
          "line-color": MAP.road,
          "line-width": ["case", ["get", "selected"], 10, 7] as unknown as number,
          "line-opacity": opacity,
        },
      },
      firstSymbol,
    );
    map.addLayer(
      {
        id: "route-line",
        type: "line",
        source: "routes",
        filter: ["!", ["get", "dashed"]],
        layout: { "line-join": "round", "line-cap": "round" },
        paint: { "line-color": ["get", "color"], "line-width": width, "line-opacity": opacity },
      },
      firstSymbol,
    );
    map.addLayer(
      {
        id: "route-line-dashed",
        type: "line",
        source: "routes",
        filter: ["get", "dashed"],
        layout: { "line-join": "round" },
        paint: {
          "line-color": ["get", "color"],
          "line-width": width,
          "line-opacity": opacity,
          "line-dasharray": [2, 1.5],
        },
      },
      firstSymbol,
    );
    map.addLayer(
      {
        id: "stops-dot",
        type: "circle",
        source: "stops",
        paint: {
          "circle-radius": 3.5,
          "circle-color": ["get", "color"],
          "circle-stroke-color": ["get", "outline"],
          "circle-stroke-width": 1.5,
          "circle-opacity": opacity,
          "circle-stroke-opacity": opacity,
        },
      },
      firstSymbol,
    );
    map.addLayer({
      id: "unserved-dot",
      type: "circle",
      source: "unserved",
      paint: {
        "circle-radius": 6,
        "circle-color": MAP.road,
        "circle-stroke-color": STATUS.failed.fg,
        "circle-stroke-width": 2.5,
      },
    });
    for (const id of ROUTE_LAYERS) {
      map.on("click", id, (e) => {
        const rid = e.features?.[0]?.properties?.id;
        if (typeof rid === "string") onSelectRef.current(rid);
      });
      map.on("mouseenter", id, () => (map.getCanvas().style.cursor = "pointer"));
      map.on("mouseleave", id, () => (map.getCanvas().style.cursor = ""));
    }
  }

  // Data: routes, stops, unserved and markers whenever they (or the selection) change.
  useEffect(() => {
    const map = mapRef.current;
    const maplibre = libRef.current;
    if (!ready || !map || !maplibre) return;
    setData(map, "routes", routeFeatures(routes, depot.location, selectedId));
    setData(map, "stops", stopFeatures(routes, selectedId));
    setData(map, "unserved", unservedFeatures(unserved));

    for (const m of markers.current) m.remove();
    markers.current = [];
    const depotEl = document.createElement("div");
    depotEl.className =
      "flex items-center gap-1.5 rounded-full bg-foreground py-1 pr-2.5 pl-1.5 text-[11px] font-bold tracking-wide text-background uppercase shadow-panel";
    depotEl.innerHTML = '<span class="size-2.5 rounded-full bg-brand-accent ring-2 ring-white"></span>';
    depotEl.append(document.createTextNode(depot.name));
    depotEl.setAttribute("data-testid", "depot-marker");
    markers.current.push(
      new maplibre.Marker({ element: depotEl, anchor: "left", offset: [-8, 0] })
        .setLngLat([depot.location.lng, depot.location.lat])
        .addTo(map),
    );
    box.current?.setAttribute("data-routes-drawn", String(routes.length));
  }, [ready, routes, selectedId, depot, unserved]);

  // The selected route's numbered stops. Stops that would overlap at this zoom share one
  // marker ("3–5"); they're regrouped after every zoom.
  useEffect(() => {
    const map = mapRef.current;
    const maplibre = libRef.current;
    if (!ready || !map || !maplibre) return;
    const sel = routes.find((r) => r.route.id === selectedId);
    const stopMarkers: Marker[] = [];
    const clear = () => {
      for (const m of stopMarkers.splice(0)) m.remove();
    };
    const draw = () => {
      clear();
      if (!sel) return;
      const { color, onColor } = routeStyle(sel.n);
      const onScreen = sel.route.stops.flatMap((s) => {
        if (!s.location) return [];
        const pt = map.project([s.location.lng, s.location.lat]);
        return [{ sequence: s.sequence, x: pt.x, y: pt.y }];
      });
      const statusOf = new Map(sel.route.stops.map((s) => [s.sequence, s.status]));
      for (const g of groupStops(onScreen)) {
        const el = document.createElement("div");
        el.className =
          "flex h-[22px] min-w-[22px] items-center justify-center rounded-full px-1.5 text-[11px] font-bold whitespace-nowrap tabular-nums ring-2 ring-white shadow";
        el.style.backgroundColor = color;
        el.style.color = onColor;
        el.textContent = groupLabel(g.sequences);
        el.setAttribute("data-testid", "stop-marker");
        el.setAttribute("data-stops", String(g.sequences.length));
        el.setAttribute("aria-hidden", "true"); // the stop list says the same in words
        const status = pinStatus(g.sequences.map((q) => statusOf.get(q)));
        if (status) {
          el.classList.add("relative");
          el.setAttribute("data-status", status);
          const badge = document.createElement("span");
          badge.className =
            "absolute -top-1.5 -right-1.5 flex size-3.5 items-center justify-center rounded-full text-[9px] leading-none font-bold text-white ring-1 ring-white";
          badge.style.backgroundColor = status === "delivered" ? STATUS.on_time.fg : STATUS.failed.fg;
          badge.textContent = status === "delivered" ? "✓" : "✗";
          el.appendChild(badge);
        }
        stopMarkers.push(
          new maplibre.Marker({ element: el }).setLngLat(map.unproject([g.x, g.y])).addTo(map),
        );
      }
    };
    draw();
    map.on("zoomend", draw);
    return () => {
      map.off("zoomend", draw);
      clear();
    };
  }, [ready, routes, selectedId]);

  // Vans: one marker per driver, gliding from where it is to each new position.
  useEffect(() => {
    const map = mapRef.current;
    const maplibre = libRef.current;
    if (!ready || !map || !maplibre || !vans) return;
    const have = vanMarkers.current;
    const seen = new Set<string>();
    for (const v of vans) {
      seen.add(v.id);
      const old = have.get(v.id);
      if (!old) {
        const el = document.createElement("div");
        el.className =
          "flex h-6 min-w-6 items-center justify-center rounded-full px-1.5 text-[11px] font-bold tabular-nums shadow-panel ring-[3px] ring-white transition-colors";
        el.setAttribute("data-testid", "van-marker");
        el.setAttribute("aria-hidden", "true"); // the routes panel says the same in words
        styleVan(el, v);
        const marker = new maplibre.Marker({ element: el }).setLngLat([v.location.lng, v.location.lat]).addTo(map);
        have.set(v.id, { marker, el, at: v.location, frame: null });
        continue;
      }
      styleVan(old.el, v);
      if (old.at.lat === v.location.lat && old.at.lng === v.location.lng) continue;
      // From wherever it is now (maybe mid-glide) to the new position.
      const shown = old.marker.getLngLat();
      const from = { lat: shown.lat, lng: shown.lng };
      const to = v.location;
      old.at = to;
      if (old.frame !== null) cancelAnimationFrame(old.frame);
      const start = performance.now();
      const step = (now: number) => {
        const t = (now - start) / GLIDE_MS;
        const p = glide(from, to, t);
        old.marker.setLngLat([p.lng, p.lat]);
        old.frame = t < 1 ? requestAnimationFrame(step) : null;
      };
      old.frame = requestAnimationFrame(step);
    }
    for (const [id, v] of have) {
      if (seen.has(id)) continue;
      if (v.frame !== null) cancelAnimationFrame(v.frame);
      v.marker.remove();
      have.delete(id);
    }
    box.current?.setAttribute("data-vans", String(have.size));
  }, [ready, vans]);

  // Fit the view: the selected route, else everything; beside the panels. Only when those points
  // change: a stop's new status (progress polls) must not pull the view away from where the
  // dispatcher is looking.
  const fitPoints = useMemo(() => {
    const sel = routes.find((r) => r.route.id === selectedId);
    const pts: LatLng[] = [depot.location];
    for (const { route } of sel ? [sel] : routes) {
      for (const s of route.stops) if (s.location) pts.push(s.location);
    }
    if (!sel) for (const u of unserved) if (u.location) pts.push(u.location);
    return pts;
  }, [routes, selectedId, depot, unserved]);
  const fitKey = `${selectedId}|${fitPoints.map((p) => `${p.lat},${p.lng}`).join(";")}`;
  useEffect(() => {
    const map = mapRef.current;
    const maplibre = libRef.current;
    if (!ready || !map || !maplibre || !box.current) return;
    if (fitPoints.length < 2) return;
    const bounds = new maplibre.LngLatBounds();
    for (const p of fitPoints) bounds.extend([p.lng, p.lat]);
    map.fitBounds(bounds, { padding: panelPadding(box.current), maxZoom: 14, duration: 400 });
    // fitPoints is read through fitKey: same points, no refit.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ready, fitKey]);

  // A focus request (Live Ops): after the fit above, so it wins when both change together.
  useEffect(() => {
    const map = mapRef.current;
    const maplibre = libRef.current;
    if (!ready || !map || !maplibre || !box.current || !focus?.points.length) return;
    const padding = panelPadding(box.current);
    if (focus.points.length === 1) {
      const [p] = focus.points;
      map.flyTo({ center: [p.lng, p.lat], zoom: Math.max(map.getZoom(), 14), padding, duration: 800 });
    } else {
      const bounds = new maplibre.LngLatBounds();
      for (const p of focus.points) bounds.extend([p.lng, p.lat]);
      map.fitBounds(bounds, { padding, maxZoom: 14, duration: 800 });
    }
    box.current.setAttribute("data-focus", String(focus.points.length));
  }, [ready, focus]);

  return (
    <>
      <div
        ref={box}
        role="application"
        aria-label="Map of the plan's routes. The route list has the same information."
        className="size-full bg-map-land"
        data-testid="planner-map"
      />
      {failed ? (
        <p className="absolute top-1/2 left-1/2 -translate-1/2 text-sm text-muted-foreground">
          The map couldn&apos;t load. The route list and timeline still work.
        </p>
      ) : null}
    </>
  );
}
