import { MapArt } from "@/components/shell/map-art";
import { TopCluster } from "@/components/shell/top-cluster";
import { loadDepots, requireSession } from "@/lib/session";

// Map layout (Live Ops, Route Planner): the map fills the screen and the UI floats above it.
// The map itself (MapLibre) arrives in #13; until then a static placeholder in the map tokens.
export default async function MapLayout({ children }: { children: React.ReactNode }) {
  const [me, depots] = await Promise.all([requireSession(), loadDepots()]);
  return (
    <div className="relative h-[calc(100dvh-var(--demo-strip,0px))] overflow-hidden">
      <MapArt routes={false} className="absolute inset-0 size-full" />
      <div className="absolute top-4 right-4 z-30">
        <TopCluster me={me} depots={depots} />
      </div>
      <main className="relative z-10 h-full p-4 md:pl-[88px]">{children}</main>
    </div>
  );
}
