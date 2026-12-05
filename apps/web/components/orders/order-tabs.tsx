import type { OrderList, OrderTab } from "@routewise/shared";
import Link from "next/link";

import { cn } from "@/lib/utils";

const TABS: { key: OrderTab; label: string; count: keyof OrderList["counts"]; tone?: string }[] = [
  { key: "all", label: "All", count: "all" },
  { key: "needs_review", label: "Needs review", count: "needsReview", tone: "bg-status-delayed-bg text-status-delayed" },
  { key: "unassigned", label: "Unassigned", count: "unassigned" },
  { key: "delivered", label: "Delivered", count: "delivered" },
  { key: "failed", label: "Failed", count: "failed", tone: "bg-status-failed-bg text-status-failed" },
  // #80: orders a route left undelivered, of any date.
  {
    key: "needs_replanning",
    label: "Needs replanning",
    count: "needsReplanning",
    tone: "bg-status-delayed-bg text-status-delayed",
  },
];

export function OrderTabs({
  current,
  counts,
  hrefFor,
}: {
  current: OrderTab;
  counts: OrderList["counts"];
  hrefFor: (tab: OrderTab) => string;
}) {
  return (
    <nav aria-label="Order views" className="flex gap-1 overflow-x-auto border-b border-border">
      {TABS.map((t) => {
        const active = t.key === current;
        const n = counts[t.count];
        return (
          <Link
            key={t.key}
            href={hrefFor(t.key)}
            aria-current={active ? "page" : undefined}
            className={cn(
              "-mb-px flex h-11 items-center gap-2 border-b-2 px-3 text-sm font-medium whitespace-nowrap",
              active
                ? "border-brand text-brand"
                : "border-transparent text-muted-foreground hover:text-foreground",
            )}
          >
            {t.label}
            <span
              className={cn(
                "rounded-full px-1.5 text-xs tabular-nums",
                n > 0 && t.tone ? t.tone : active ? "bg-brand-subtle text-brand" : "bg-muted text-muted-foreground",
              )}
            >
              {n}
            </span>
          </Link>
        );
      })}
    </nav>
  );
}
