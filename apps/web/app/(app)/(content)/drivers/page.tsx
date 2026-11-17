import { UsersRound } from "lucide-react";
import type { Metadata } from "next";

import { ContentPlaceholder } from "@/components/shell/placeholders";

export const metadata: Metadata = { title: "Drivers" };

export default function Page() {
  return (
    <ContentPlaceholder
      title="Drivers"
      icon={UsersRound}
      empty="No drivers yet"
      hint="Add drivers so they can sign in to the driver app and be assigned to routes."
    />
  );
}
