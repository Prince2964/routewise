import { STATUS, type DeliveryStatus } from "@routewise/shared";
import { CircleCheck, CircleX, ClockAlert, Clock } from "lucide-react";

import { cn } from "@/lib/utils";

const ICONS = { on_time: Clock, delayed: ClockAlert, failed: CircleX, completed: CircleCheck };
const STYLES: Record<DeliveryStatus, string> = {
  on_time: "bg-status-on-time-bg text-status-on-time",
  delayed: "bg-status-delayed-bg text-status-delayed",
  failed: "bg-status-failed-bg text-status-failed",
  completed: "bg-status-completed-bg text-status-completed",
};

/** Delivery status: always icon + label, never colour alone. */
export function StatusPill({
  status,
  label,
  className,
}: {
  status: DeliveryStatus;
  /** Overrides the default label, e.g. "Delayed 12 min". */
  label?: string;
  className?: string;
}) {
  const Icon = ICONS[status];
  return (
    <span
      className={cn(
        "inline-flex h-[22px] items-center gap-1 rounded-full px-2 text-xs font-medium whitespace-nowrap",
        STYLES[status],
        className,
      )}
    >
      <Icon aria-hidden className="size-3.5" />
      {label ?? STATUS[status].label}
    </span>
  );
}
