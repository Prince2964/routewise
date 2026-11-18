import { cn } from "@/lib/utils";

/** Active / Inactive, as text with a dot (never colour alone). */
export function ActiveBadge({ active, className }: { active: boolean; className?: string }) {
  return (
    <span
      className={cn(
        "inline-flex h-[22px] items-center gap-1.5 rounded-full px-2 text-xs font-medium whitespace-nowrap",
        active ? "bg-status-on-time-bg text-status-on-time" : "bg-status-completed-bg text-status-completed",
        className,
      )}
    >
      <span aria-hidden className="size-1.5 rounded-full bg-current" />
      {active ? "Active" : "Inactive"}
    </span>
  );
}
