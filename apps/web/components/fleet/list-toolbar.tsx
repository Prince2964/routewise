"use client";

import { Search } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { useHrefWith } from "@/lib/use-href";

const ALL = "all";

export type ToolbarFilter = {
  param: string;
  label: string;
  allLabel: string;
  options: { value: string; label: string }[];
};

/** Search box and filter selects. State lives in the URL, so a filtered list can be shared. */
export function ListToolbar({
  searchLabel,
  filters,
}: {
  searchLabel: string;
  filters: ToolbarFilter[];
}) {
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
    const t = setTimeout(() => router.replace(hrefWith({ q: q.trim() || null })), 250);
    return () => clearTimeout(t);
    // Only typing should trigger a search, not URL changes from elsewhere.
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
          aria-label={searchLabel}
          placeholder={searchLabel}
          value={q}
          onChange={(e) => setQ(e.target.value)}
          className="h-10 bg-card pl-9"
        />
      </div>
      {filters.map((f) => (
        <Select
          key={f.param}
          value={params.get(f.param) ?? ALL}
          onValueChange={(v) => router.replace(hrefWith({ [f.param]: v === ALL ? null : v }))}
        >
          <SelectTrigger aria-label={f.label} className="h-10 min-w-36 bg-card">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value={ALL}>{f.allLabel}</SelectItem>
            {f.options.map((o) => (
              <SelectItem key={o.value} value={o.value}>
                {o.label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      ))}
    </div>
  );
}
