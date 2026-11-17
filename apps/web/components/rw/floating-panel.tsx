import { cn } from "@/lib/utils";

/** A panel floating over the map: 96% white + blur (AA for all text over any map area). */
export function FloatingPanel({ className, ...props }: React.ComponentProps<"section">) {
  return (
    <section
      className={cn("rounded-xl bg-panel shadow-panel backdrop-blur-[16px]", className)}
      {...props}
    />
  );
}
