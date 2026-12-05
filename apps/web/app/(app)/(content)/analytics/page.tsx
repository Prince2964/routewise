import type { Analytics, Driver, Vehicle } from "@routewise/shared";
import type { Metadata } from "next";

import { AnalyticsFilters } from "@/components/analytics/analytics-filters";
import { AnalyticsView } from "@/components/analytics/analytics-view";
import { PageHeader } from "@/components/rw/page-header";
import { apiQuery, parseRange, rangeEnding, rangeLabel, todayIn } from "@/lib/analytics";
import { apiGet, loadDepots, requireSession } from "@/lib/session";

export const metadata: Metadata = { title: "Analytics" };

type Params = {
  range?: string;
  depot?: string;
  driver?: string;
  vehicle?: string;
};

export default async function Page({ searchParams }: { searchParams: Promise<Params> }) {
  const sp = await searchParams;
  const me = await requireSession();
  const { start, end } = rangeEnding(todayIn(me.org.timezone), parseRange(sp.range));
  const q = {
    start,
    end,
    depot: sp.depot,
    driver: sp.driver,
    vehicle: sp.vehicle,
  };
  const [depots, drivers, vehicles, data] = await Promise.all([
    loadDepots(),
    apiGet<Driver[]>("/v1/drivers"),
    apiGet<Vehicle[]>("/v1/vehicles"),
    apiGet<Analytics>(`/v1/analytics${apiQuery(q)}`),
  ]);
  const depot = depots.find((d) => d.id === sp.depot) ?? null;
  const exportParams = new URLSearchParams({ start, end });
  for (const k of ["depot", "driver", "vehicle"] as const) if (sp[k]) exportParams.set(k, sp[k]);
  const exportBase = `/api/analytics/export?${exportParams.toString()}`;

  return (
    <>
      <PageHeader title="Analytics" subtitle={[depot?.name, rangeLabel(start, end)].filter(Boolean).join(" · ")} />
      <div className="mt-6">
        <AnalyticsFilters
          drivers={drivers.map((d) => ({ value: d.id, label: d.name }))}
          vehicles={vehicles
            .filter((v) => !sp.depot || v.depot?.id === sp.depot)
            .map((v) => ({
              value: v.id,
              label: v.registrationNumber ?? v.name ?? "Vehicle",
            }))}
          exportHref={exportBase}
        />
      </div>
      <AnalyticsView data={data} exportBase={exportBase} />
    </>
  );
}
