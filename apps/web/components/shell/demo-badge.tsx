import { FlaskConical } from "lucide-react";

/**
 * The public demo (#120): a thin strip across the top of every console page, in the page's flow
 * (sticky), so it pushes the page down and never covers a control. The layouts and the icon
 * dock make room for it with `--demo-strip` (its height; 0 outside a demo org), set by the
 * console's layout (`app/(app)/layout.tsx`).
 */
export const DEMO_NOTE = "Public demo: reset every night at 05:00 IST. Don't enter real customer data.";
export const DEMO_STRIP = "[--demo-strip:28px]";

export function DemoBanner() {
  return (
    <div
      role="note"
      title={DEMO_NOTE}
      data-testid="demo-banner"
      className="sticky top-0 z-50 flex h-[var(--demo-strip)] items-center justify-center gap-1.5 bg-status-delayed-bg px-4 text-xs font-semibold text-status-delayed"
    >
      <FlaskConical aria-hidden className="size-3.5 shrink-0" />
      <span className="truncate">{DEMO_NOTE}</span>
    </div>
  );
}
