import { ROUTE_COLORS } from "@routewise/shared";

// Decorative map (land, roads, Yamuna, routes from a hub) in the map tokens. Used behind the
// login brand panel and as the map layout's placeholder until MapLibre arrives (#13).
const ROUTES: [number, number][][] = [
  [[50, 52], [38, 40], [24, 30], [14, 22]],
  [[50, 52], [46, 36], [44, 22]],
  [[50, 52], [64, 40], [76, 28], [86, 20]],
  [[50, 52], [68, 54], [84, 56], [94, 60]],
  [[50, 52], [40, 62], [30, 72], [20, 84]],
  [[50, 52], [56, 68], [60, 82], [64, 94]],
];

export function MapArt({ routes = true, className }: { routes?: boolean; className?: string }) {
  return (
    <svg
      aria-hidden
      className={className}
      viewBox="0 0 100 100"
      preserveAspectRatio="xMidYMid slice"
    >
      <rect width="100" height="100" fill="var(--map-land)" />
      <g stroke="var(--map-road)" strokeLinecap="round" fill="none">
        <path d="M-5 30 C 25 26, 60 34, 105 28" strokeWidth="1.6" />
        <path d="M-5 70 C 30 76, 70 64, 105 72" strokeWidth="1.6" />
        <path d="M22 -5 C 18 30, 30 70, 26 105" strokeWidth="1.2" />
        <path d="M78 -5 C 82 35, 70 70, 76 105" strokeWidth="1.2" />
        <path d="M-5 50 L 105 46" strokeWidth="0.8" />
        <path d="M40 -5 L 36 105" strokeWidth="0.8" />
      </g>
      <path
        d="M58 -5 C 52 20, 62 40, 54 60 S 50 90, 58 105"
        stroke="var(--map-water)"
        strokeWidth="5"
        fill="none"
      />
      {routes ? (
        <g fill="none" strokeLinecap="round" strokeLinejoin="round" opacity="0.75">
          {ROUTES.map((pts, i) => (
            <polyline
              key={i}
              points={pts.map((p) => p.join(",")).join(" ")}
              stroke={ROUTE_COLORS[i]}
              strokeWidth="0.7"
            />
          ))}
          <circle cx="50" cy="52" r="1.6" fill="var(--brand)" stroke="#fff" strokeWidth="0.5" />
        </g>
      ) : null}
    </svg>
  );
}
