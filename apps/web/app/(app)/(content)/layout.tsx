import { TopCluster } from "@/components/shell/top-cluster";
import { loadDepots, requireSession } from "@/lib/session";

// Content layout (Orders, Vehicles, Drivers, Analytics, Settings): page background, white cards.
// The top-right cluster is pinned; --cluster-space keeps page headers clear of it.
export default async function ContentLayout({ children }: { children: React.ReactNode }) {
  const [me, depots] = await Promise.all([requireSession(), loadDepots()]);
  return (
    <div className="relative min-h-dvh [--cluster-space:64px] sm:[--cluster-space:380px] lg:[--cluster-space:500px]">
      <div className="absolute top-4 right-4 z-30 md:top-6 md:right-6">
        <TopCluster me={me} depots={depots} />
      </div>
      <main className="px-4 pt-5 pb-10 md:pt-7 md:pr-8 md:pl-[104px]">{children}</main>
    </div>
  );
}
