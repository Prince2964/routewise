import { Truck } from "lucide-react";
import type { Metadata } from "next";

import { ContentPlaceholder } from "@/components/shell/placeholders";

export const metadata: Metadata = { title: "Vehicles" };

export default function Page() {
  return (
    <ContentPlaceholder
      title="Vehicles"
      icon={Truck}
      empty="No vehicles yet"
      hint="Add your vans and trucks, with their capacity and shift, so routes can be planned for them."
    />
  );
}
