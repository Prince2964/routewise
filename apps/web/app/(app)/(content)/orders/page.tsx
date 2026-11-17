import { ClipboardList } from "lucide-react";
import type { Metadata } from "next";

import { ContentPlaceholder } from "@/components/shell/placeholders";

export const metadata: Metadata = { title: "Orders" };

export default function Page() {
  return (
    <ContentPlaceholder
      title="Orders"
      icon={ClipboardList}
      empty="No orders yet"
      hint="Orders uploaded from a CSV appear here, ready to plan."
    />
  );
}
