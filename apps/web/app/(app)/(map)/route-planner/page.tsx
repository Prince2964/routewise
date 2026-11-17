import { Route } from "lucide-react";
import type { Metadata } from "next";

import { MapPlaceholder } from "@/components/shell/placeholders";

export const metadata: Metadata = { title: "Route Planner" };

export default function Page() {
  return (
    <MapPlaceholder
      title="Route Planner"
      icon={Route}
      empty="No plan yet"
      hint="Upload orders, then optimize them into routes for your vans. Plans you can review and publish appear here."
    />
  );
}
