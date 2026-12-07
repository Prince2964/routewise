import { TopCluster } from "@/components/shell/top-cluster";
import { loadDepots, requireSession } from "@/lib/session";

// Content layout (Orders, Vehicles, Drivers, Analytics, Settings): page background, white cards.
// The top-right cluster is pinned; --cluster-space (its measured width, `ClusterSpace`) keeps
// page headers clear of it.
export default async function ContentLayout({ children }: { children: React.ReactNode }) {
  const [me, depots] = await Promise.all([requireSession(), loadDepots()]);
  return (
    <div className="relative min-h-[calc(100dvh-var(--demo-strip,0px))]">
      <div className="absolute top-4 right-4 z-30 md:top-6 md:right-6">
        <TopCluster me={me} depots={depots} />
      </div>
      <main className="px-4 pt-5 pb-10 md:pt-7 md:pr-8 md:pl-[104px]">{children}</main>
    </div>
  );
}
