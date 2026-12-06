import { FlaskConical } from "lucide-react";

/**
 * The public demo (#120): on every console page, in the top-right cluster, so it never covers
 * a map's controls. The whole sentence from 1536px; "Demo" (with the rest for screen readers
 * and as a tooltip) below.
 */
export const DEMO_NOTE = "Public demo: reset every night at 05:00 IST. Don't enter real customer data.";

export function DemoBadge() {
  return (
    <span
      role="note"
      title={DEMO_NOTE}
      data-testid="demo-badge"
      className="flex shrink-0 items-center gap-1.5 rounded-lg bg-status-delayed-bg px-2 py-1 text-xs font-semibold whitespace-nowrap text-status-delayed"
    >
      <FlaskConical aria-hidden className="size-3.5 shrink-0" />
      <span className="2xl:hidden">
        Demo<span className="sr-only">. {DEMO_NOTE}</span>
      </span>
      <span className="hidden 2xl:inline">{DEMO_NOTE}</span>
    </span>
  );
}
