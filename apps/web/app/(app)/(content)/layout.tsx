import { TopCluster } from "@/components/shell/top-cluster";
import { requireSession } from "@/lib/session";

// Content layout (Orders, Vehicles, Drivers, Analytics, Settings): page background, white cards.
// The top-right cluster is pinned; --cluster-space keeps page headers clear of it.
export default async function ContentLayout({ children }: { children: React.ReactNode }) {
  const me = await requireSession();
  return (
    <div className="relative min-h-dvh [--cluster-space:64px] sm:[--cluster-space:340px]">
      <div className="absolute top-4 right-4 z-30 md:top-6 md:right-6">
        <TopCluster me={me} />
      </div>
      <main className="px-4 pt-5 pb-10 md:pt-7 md:pr-8 md:pl-[104px]">{children}</main>
    </div>
  );
}
