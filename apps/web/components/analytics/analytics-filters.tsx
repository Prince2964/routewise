"use client";

import { Download } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";

import { Button } from "@/components/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { DEFAULT_RANGE, RANGES } from "@/lib/analytics";
import { useHrefWith } from "@/lib/use-href";

const ALL = "all";

type Option = { value: string; label: string };

/** Date range, driver and van. State lives in the URL (?range=&driver=&vehicle=). */
export function AnalyticsFilters({
  drivers,
  vehicles,
  exportHref,
}: {
  drivers: Option[];
  vehicles: Option[];
  exportHref: string;
}) {
  const router = useRouter();
  const params = useSearchParams();
  const hrefWith = useHrefWith();
  const pick = (param: string, value: string, fallback: string) =>
    router.replace(hrefWith({ [param]: value === fallback ? null : value }));

  return (
    <div role="search" aria-label="Filters" className="flex flex-wrap items-center gap-3">
      <Select
        value={params.get("range") ?? String(DEFAULT_RANGE)}
        onValueChange={(v) => pick("range", v, String(DEFAULT_RANGE))}
      >
        <SelectTrigger aria-label="Date range" className="h-10 min-w-36 bg-card">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          {RANGES.map((n) => (
            <SelectItem key={n} value={String(n)}>
              Last {n} days
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
      <Select value={params.get("driver") ?? ALL} onValueChange={(v) => pick("driver", v, ALL)}>
        <SelectTrigger aria-label="Filter by driver" className="h-10 min-w-36 bg-card">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          <SelectItem value={ALL}>All drivers</SelectItem>
          {drivers.map((o) => (
            <SelectItem key={o.value} value={o.value}>
              {o.label}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
      <Select value={params.get("vehicle") ?? ALL} onValueChange={(v) => pick("vehicle", v, ALL)}>
        <SelectTrigger aria-label="Filter by vehicle" className="h-10 min-w-36 bg-card">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          <SelectItem value={ALL}>All vehicles</SelectItem>
          {vehicles.map((o) => (
            <SelectItem key={o.value} value={o.value}>
              {o.label}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
      <Button asChild variant="outline" className="h-10 bg-card">
        <a href={exportHref} download>
          <Download aria-hidden />
          Export CSV
        </a>
      </Button>
    </div>
  );
}
