import { routeStyle } from "@routewise/shared";

import { cn } from "@/lib/utils";

/** Numbered route chip in its route colour. Routes 11+ reuse colours with a dashed outline. */
export function RouteChip({ n, className }: { n: number; className?: string }) {
  const { color, onColor, dashed, label } = routeStyle(n);
  return (
    <span
      className={cn(
        "inline-flex h-5 min-w-7 items-center justify-center rounded-md px-1 text-[11px] font-bold tabular-nums",
        dashed && "outline-2 outline-offset-1 outline-dashed",
        className,
      )}
      style={{ backgroundColor: color, color: onColor, outlineColor: dashed ? color : undefined }}
    >
      {label}
    </span>
  );
}
