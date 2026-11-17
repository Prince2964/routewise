import { Settings } from "lucide-react";
import type { Metadata } from "next";

import { ContentPlaceholder } from "@/components/shell/placeholders";

export const metadata: Metadata = { title: "Settings" };

export default function Page() {
  return (
    <ContentPlaceholder
      title="Settings"
      icon={Settings}
      empty="Nothing to set yet"
      hint="Organisation and account settings will appear here."
    />
  );
}
