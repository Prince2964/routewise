import type { GeocodeStatus, OrderStatus } from "@routewise/shared";
import { CircleCheck, CircleX, Loader2, MapPinOff, TriangleAlert } from "lucide-react";

import { cn } from "@/lib/utils";

const BASE =
  "inline-flex h-[22px] items-center gap-1 rounded-full px-2 text-xs font-medium whitespace-nowrap";

const PIN: Record<GeocodeStatus, { label: string; className: string; icon: typeof CircleCheck }> =
  {
    ok: { label: "OK", className: "bg-status-on-time-bg text-status-on-time", icon: CircleCheck },
    manual: { label: "OK", className: "bg-status-on-time-bg text-status-on-time", icon: CircleCheck },
    low_confidence: {
      label: "Check pin",
      className: "bg-status-delayed-bg text-status-delayed",
      icon: TriangleAlert,
    },
    pincode_fallback: {
      label: "Approx.",
      className: "bg-status-delayed-bg text-status-delayed",
      icon: TriangleAlert,
    },
    failed: { label: "Not found", className: "bg-status-failed-bg text-status-failed", icon: MapPinOff },
    pending: {
      label: "Locating…",
      className: "bg-status-completed-bg text-status-completed",
      icon: Loader2,
    },
  };

const PIN_TITLE: Partial<Record<GeocodeStatus, string>> = {
  manual: "Pin set by a dispatcher",
  low_confidence: "The address matched only roughly: check the pin",
  pincode_fallback: "Address not found: pinned at the pincode's centre",
  failed: "Address and pincode not found",
};

/** Pin quality for an order's address. Always text + icon, never colour alone. */
export function PinBadge({ status }: { status: GeocodeStatus }) {
  const p = PIN[status];
  const Icon = p.icon;
  return (
    <span className={cn(BASE, p.className)} title={PIN_TITLE[status]}>
      <Icon aria-hidden className={cn("size-3.5", status === "pending" && "animate-spin")} />
      {p.label}
    </span>
  );
}

const ORDER: Record<OrderStatus, { label: string; className: string }> = {
  pending: { label: "Unplanned", className: "bg-status-completed-bg text-status-completed" },
  planned: { label: "Planned", className: "bg-status-completed-bg text-status-completed" },
  assigned: { label: "Assigned", className: "bg-brand-subtle text-brand" },
  out_for_delivery: { label: "Out for delivery", className: "bg-brand-subtle text-brand" },
  delivered: { label: "Delivered", className: "bg-status-on-time-bg text-status-on-time" },
  failed: { label: "Failed", className: "bg-status-failed-bg text-status-failed" },
  cancelled: { label: "Cancelled", className: "bg-status-completed-bg text-status-completed" },
  // #60: its route ended without a visit; a dispatcher replans it.
  carried_over: { label: "Needs replanning", className: "bg-status-delayed-bg text-status-delayed" },
};

export function OrderStatusBadge({ status }: { status: OrderStatus }) {
  const s = ORDER[status];
  return (
    <span className={cn(BASE, s.className)}>
      {status === "failed" ? <CircleX aria-hidden className="size-3.5" /> : null}
      {s.label}
    </span>
  );
}
