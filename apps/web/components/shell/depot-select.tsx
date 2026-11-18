"use client";

import type { Depot } from "@routewise/shared";
import { Warehouse } from "lucide-react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";

import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { DEPOT_PARAM } from "@/lib/depot-param";

const ALL = "all";

/** Top-right depot filter (#10). Hidden when the org has no depots. */
export function DepotSelect({ depots }: { depots: Pick<Depot, "id" | "name">[] }) {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  if (depots.length === 0) return null;
  const current = params.get(DEPOT_PARAM);
  const value = depots.some((d) => d.id === current) ? (current as string) : ALL;

  function choose(next: string) {
    const p = new URLSearchParams(params.toString());
    if (next === ALL) p.delete(DEPOT_PARAM);
    else p.set(DEPOT_PARAM, next);
    p.delete("id"); // the selected row may not be in the new depot
    p.delete("edit");
    const qs = p.toString();
    router.push(qs ? `${pathname}?${qs}` : pathname);
  }

  return (
    <Select value={value} onValueChange={choose}>
      <SelectTrigger
        aria-label="Filter by depot"
        data-testid="depot-select"
        className="h-9 max-w-44 gap-1.5 border-0 bg-transparent shadow-none hover:bg-accent"
      >
        <Warehouse aria-hidden className="size-4 text-muted-foreground" />
        <SelectValue />
      </SelectTrigger>
      <SelectContent align="end">
        <SelectItem value={ALL}>All depots</SelectItem>
        {depots.map((d) => (
          <SelectItem key={d.id} value={d.id}>
            {d.name}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}
