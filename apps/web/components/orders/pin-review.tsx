"use client";

import type { GeocodeReason, Order, OrderAddress, PincodeInfo } from "@routewise/shared";
import { Loader2, MapPin } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { toast } from "sonner";

import { PinBadge } from "@/components/orders/badges";
import { PinMap } from "@/components/orders/pin-map";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import type { ActionResult } from "@/lib/action-result";
import { formatLatLng, type LatLngValue, parseLatLng } from "@/lib/latlng";
import { runAction } from "@/lib/run-action";
import { useHrefWith } from "@/lib/use-href";

export const REASON_TEXT: Record<GeocodeReason, string> = {
  pincode_mismatch: "The address was found in a different pincode than the one given.",
  far_from_pincode: "The pin is far from the pincode's area.",
  low_confidence: "The address only matched roughly.",
  pincode_fallback: "The address wasn't found, so the pin is at the pincode's centre.",
  not_found: "Neither the address nor the pincode was found.",
};

const PROVIDER_NAME: Record<string, string> = {
  mappls: "Mappls",
  nominatim: "OpenStreetMap Nominatim",
  google: "Google",
  fake: "test geocoder",
};

/** Check and correct one flagged pin: drag it, or type coordinates, then save. */
export function PinReview({
  order,
  pincode,
  nextHref,
  save,
}: {
  order: Order;
  pincode: PincodeInfo | null;
  /** The next flagged order, if any. */
  nextHref: string | null;
  save: (addressId: string, location: LatLngValue) => Promise<ActionResult<OrderAddress>>;
}) {
  const router = useRouter();
  const hrefWith = useHrefWith();
  const a = order.address;
  const start = a.location ?? pincode?.location ?? { lat: 28.6139, lng: 77.209 };
  const [pin, setPin] = useState<LatLngValue>(start);
  const [text, setText] = useState(formatLatLng(start));
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const moved = pin.lat !== start.lat || pin.lng !== start.lng;

  function move(p: LatLngValue) {
    setPin(p);
    setText(formatLatLng(p));
    setError(null);
  }

  async function onSave() {
    const parsed = parseLatLng(text);
    if ("error" in parsed) {
      setError(parsed.error);
      return;
    }
    setSaving(true);
    try {
      const r = await runAction(() => save(a.id, parsed));
      if (!r.ok) {
        setError(r.fieldErrors.location ?? r.message);
        return;
      }
      toast.success("Pin saved. It's used for this address from now on.");
      router.push(nextHref ?? hrefWith({ review: null }));
      router.refresh();
    } finally {
      setSaving(false);
    }
  }

  const provider = a.geocodeProvider && PROVIDER_NAME[a.geocodeProvider];
  return (
    <div className="flex flex-col gap-4">
      <div>
        <p className="font-mono text-[13px] font-semibold">{order.externalRef}</p>
        <p className="mt-0.5 text-sm">{a.text}</p>
        {a.landmark ? <p className="text-xs text-muted-foreground">Landmark: {a.landmark}</p> : null}
        <div className="mt-2 flex items-center gap-2">
          <PinBadge status={a.geocodeStatus} />
          {a.pincode ? <span className="font-mono text-xs text-muted-foreground">{a.pincode}</span> : null}
        </div>
        {a.geocodeReason ? (
          <p className="mt-2 text-sm text-status-delayed" data-testid="review-reason">
            {REASON_TEXT[a.geocodeReason]}
          </p>
        ) : null}
      </div>

      <PinMap
        key={a.id}
        pin={pin}
        centroid={pincode?.location}
        attribution={provider ? `Geocoding: ${provider}` : undefined}
        onMove={move}
      />
      {pincode ? (
        <p className="text-xs text-muted-foreground">
          Dashed ring: centre of pincode {pincode.pincode}
          {pincode.district ? ` (${pincode.district})` : ""}
          {pincode.source === "geonames" ? ", approximate" : ""}.
        </p>
      ) : null}

      <div>
        <Label htmlFor="pin-coordinates">Coordinates</Label>
        <Input
          id="pin-coordinates"
          value={text}
          onChange={(e) => {
            setText(e.target.value);
            const p = parseLatLng(e.target.value);
            if (!("error" in p)) {
              setPin(p);
              setError(null);
            }
          }}
          aria-invalid={error ? true : undefined}
          aria-describedby="pin-coordinates-help"
          inputMode="decimal"
          className="mt-1 h-10 font-mono text-sm"
        />
        <p id="pin-coordinates-help" className="mt-1 text-xs text-muted-foreground">
          Drag the pin, or type latitude, longitude (a map link with @lat,lng works too).
        </p>
        {error ? (
          <p role="alert" className="mt-1 text-sm text-status-failed">
            {error}
          </p>
        ) : null}
      </div>

      <div className="flex items-center gap-2">
        <Button onClick={onSave} disabled={saving} className="flex-1">
          {saving ? <Loader2 aria-hidden className="animate-spin" /> : <MapPin aria-hidden />}
          {moved || a.geocodeStatus !== "ok" ? "Save pin" : "Confirm pin"}
        </Button>
        {nextHref ? (
          <Button asChild variant="outline">
            <Link href={nextHref}>Next flagged</Link>
          </Button>
        ) : null}
      </div>
    </div>
  );
}
