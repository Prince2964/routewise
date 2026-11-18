import { ChevronLeft, ChevronRight } from "lucide-react";
import Link from "next/link";

import { cn } from "@/lib/utils";

/** "Showing 1–25 of 186 orders" with page links (1 … 4 5 6 … 8). */
export function Pagination({
  page,
  pageSize,
  total,
  hrefFor,
}: {
  page: number;
  pageSize: number;
  total: number;
  hrefFor: (page: number) => string;
}) {
  const pages = Math.max(1, Math.ceil(total / pageSize));
  const from = total === 0 ? 0 : (page - 1) * pageSize + 1;
  const to = Math.min(total, page * pageSize);
  const shown = [...new Set([1, page - 1, page, page + 1, pages])]
    .filter((p) => p >= 1 && p <= pages)
    .sort((a, b) => a - b);

  const linkClass = "flex size-9 items-center justify-center rounded-md border border-border text-sm";
  return (
    <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border px-5 py-3">
      <p className="text-sm text-muted-foreground">
        Showing{" "}
        <span className="font-medium text-foreground tabular-nums">
          {from}–{to}
        </span>{" "}
        of <span className="font-medium text-foreground tabular-nums">{total}</span> orders
      </p>
      {pages > 1 ? (
        <nav aria-label="Pages" className="flex items-center gap-1">
          {page > 1 ? (
            <Link href={hrefFor(page - 1)} aria-label="Previous page" className={linkClass}>
              <ChevronLeft aria-hidden className="size-4" />
            </Link>
          ) : null}
          {shown.map((p, i) => (
            <span key={p} className="flex items-center gap-1">
              {i > 0 && p - shown[i - 1] > 1 ? (
                <span aria-hidden className="px-1 text-muted-foreground">
                  …
                </span>
              ) : null}
              <Link
                href={hrefFor(p)}
                aria-current={p === page ? "page" : undefined}
                aria-label={`Page ${p}`}
                className={cn(linkClass, p === page && "border-brand bg-brand text-white")}
              >
                {p}
              </Link>
            </span>
          ))}
          {page < pages ? (
            <Link href={hrefFor(page + 1)} aria-label="Next page" className={linkClass}>
              <ChevronRight aria-hidden className="size-4" />
            </Link>
          ) : null}
        </nav>
      ) : null}
    </div>
  );
}
