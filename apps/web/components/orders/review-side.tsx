"use client";

import type { Order, PincodeInfo } from "@routewise/shared";

import { setPin } from "@/app/(app)/(content)/orders/actions";
import { SidePanel } from "@/components/fleet/side-panel";
import { PinReview } from "@/components/orders/pin-review";
import { useHrefWith } from "@/lib/use-href";

/** The pin review card beside the table (a sheet on small screens). Open while ?review=. */
export function ReviewSide({
  order,
  pincode,
  nextHref,
}: {
  order: Order | null;
  pincode: PincodeInfo | null;
  nextHref: string | null;
}) {
  const hrefWith = useHrefWith();
  return (
    <SidePanel
      open={order !== null}
      title="Check pin"
      description={order?.customerName ?? undefined}
      closeHref={hrefWith({ review: null })}
    >
      {order ? (
        <PinReview key={order.id} order={order} pincode={pincode} nextHref={nextHref} save={setPin} />
      ) : null}
    </SidePanel>
  );
}
