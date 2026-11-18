"use client";

import { CalendarDays, Download, Search } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { useHrefWith } from "@/lib/use-href";

/** Search box and delivery-date picker. Both live in the URL (?q=, ?date=). */
export function OrdersToolbar({ date, today }: { date: string; today: string }) {
  const router = useRouter();
  const params = useSearchParams();
  const hrefWith = useHrefWith();
  const [q, setQ] = useState(params.get("q") ?? "");
  const first = useRef(true);

  useEffect(() => {
    if (first.current) {
      first.current = false;
      return;
    }
    const t = setTimeout(() => router.replace(hrefWith({ q: q.trim() || null, page: null })), 250);
    return () => clearTimeout(t);
    // Only typing triggers a search.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [q]);

  return (
    <div role="search" className="flex flex-wrap items-center gap-3">
      <div className="relative w-full sm:w-80">
        <Search
          aria-hidden
          className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground"
        />
        <Input
          type="search"
          aria-label="Search order, customer, phone or area"
          placeholder="Search order, customer, phone or area"
          value={q}
          onChange={(e) => setQ(e.target.value)}
          className="h-10 bg-card pl-9"
        />
      </div>
      <div className="flex items-center gap-2">
        <label htmlFor="order-date" className="flex items-center gap-1.5 text-sm text-muted-foreground">
          <CalendarDays aria-hidden className="size-4" />
          Delivery date
        </label>
        <Input
          id="order-date"
          type="date"
          value={date}
          onChange={(e) =>
            e.target.value &&
            router.replace(hrefWith({ date: e.target.value === today ? null : e.target.value, page: null }))
          }
          className="h-10 w-40 bg-card"
        />
        {date !== today ? (
          <Button variant="ghost" size="sm" onClick={() => router.replace(hrefWith({ date: null, page: null }))}>
            Today
          </Button>
        ) : null}
      </div>
    </div>
  );
}

export function TemplateMenu() {
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="outline">
          <Download aria-hidden />
          Download template
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">
        <DropdownMenuItem asChild>
          <a href="/api/orders/template?format=xlsx" download>
            Excel (.xlsx)
          </a>
        </DropdownMenuItem>
        <DropdownMenuItem asChild>
          <a href="/api/orders/template?format=csv" download>
            CSV
          </a>
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
