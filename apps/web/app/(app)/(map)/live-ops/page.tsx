import { Radar } from "lucide-react";
import type { Metadata } from "next";

import { MapPlaceholder, istNow } from "@/components/shell/placeholders";

export const metadata: Metadata = { title: "Live Ops" };
export const dynamic = "force-dynamic";

export default function Page() {
  return (
    <MapPlaceholder
      title="Live Ops"
      subtitle={istNow()}
      icon={Radar}
      empty="No routes are running yet"
      hint="When drivers start today's published routes, their vans, progress and alerts appear here."
    />
  );
}
