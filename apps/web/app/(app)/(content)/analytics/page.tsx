import { BarChart3 } from "lucide-react";
import type { Metadata } from "next";

import { ContentPlaceholder } from "@/components/shell/placeholders";

export const metadata: Metadata = { title: "Analytics" };

export default function Page() {
  return (
    <ContentPlaceholder
      title="Analytics"
      icon={BarChart3}
      empty="No data yet"
      hint="Km planned vs actual, on-time % and km saved appear here once routes have run."
    />
  );
}
