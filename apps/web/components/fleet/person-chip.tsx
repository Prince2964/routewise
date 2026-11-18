import { initials } from "@/lib/initials";
import { cn } from "@/lib/utils";

/** Initials circle + name. */
export function PersonChip({
  name,
  size = "sm",
  className,
}: {
  name: string;
  size?: "sm" | "lg";
  className?: string;
}) {
  return (
    <span className={cn("inline-flex items-center gap-2.5", className)}>
      <span
        aria-hidden
        className={cn(
          "flex shrink-0 items-center justify-center rounded-full bg-muted font-semibold text-muted-foreground",
          size === "sm" ? "size-8 text-xs" : "size-14 rounded-xl bg-brand text-lg text-white",
        )}
      >
        {initials(name)}
      </span>
      <span className="truncate">{name}</span>
    </span>
  );
}
