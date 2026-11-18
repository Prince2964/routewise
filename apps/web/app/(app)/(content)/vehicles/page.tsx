import type { Driver, Vehicle } from "@routewise/shared";
import { Plus, Truck } from "lucide-react";
import type { Metadata } from "next";
import Link from "next/link";

import { ListToolbar } from "@/components/fleet/list-toolbar";
import { VehiclePanel } from "@/components/fleet/vehicle-panel";
import { VehiclesTable } from "@/components/fleet/vehicles-table";
import { EmptyState } from "@/components/rw/empty-state";
import { PageHeader } from "@/components/rw/page-header";
import { Button } from "@/components/ui/button";
import { plural } from "@/lib/format";
import { type ListParams, listQuery, pageHref } from "@/lib/list-params";
import { apiGet, loadDepots, requireSession } from "@/lib/session";

export const metadata: Metadata = { title: "Vehicles" };

export default async function Page({ searchParams }: { searchParams: Promise<ListParams> }) {
  const sp = await searchParams;
  const [me, depots, all, shown, drivers] = await Promise.all([
    requireSession(),
    loadDepots(),
    // Everything in the depot (counts, type options, the selected row) and the filtered list.
    apiGet<Vehicle[]>(`/v1/vehicles${listQuery(sp, { depotOnly: true })}`),
    apiGet<Vehicle[]>(`/v1/vehicles${listQuery(sp, { type: true })}`),
    apiGet<Driver[]>("/v1/drivers?active=true"),
  ]);
  const depot = depots.find((d) => d.id === sp.depot) ?? null;
  const types = [...new Set(all.map((v) => v.vehicleType).filter((t): t is string => !!t))].sort();
  const selected = sp.id
    ? (all.find((v) => v.id === sp.id) ?? shown.find((v) => v.id === sp.id) ?? null)
    : null;
  const mode = sp.new ? "new" : selected ? "edit" : null;
  const filtered = Boolean(sp.q || sp.type || sp.status);

  return (
    <>
      <PageHeader
        title="Vehicles"
        subtitle={[plural(all.length, "vehicle"), depot?.name].filter(Boolean).join(" · ")}
        actions={
          <Button asChild>
            <Link href={pageHref("/vehicles", sp, { new: "1", id: null })}>
              <Plus aria-hidden />
              Add vehicle
            </Link>
          </Button>
        }
      />
      <div className="mt-6">
        <ListToolbar
          searchLabel="Search number or driver"
          filters={[
            {
              param: "type",
              label: "Filter by type",
              allLabel: "All types",
              options: types.map((t) => ({ value: t, label: t })),
            },
            {
              param: "status",
              label: "Filter by status",
              allLabel: "All statuses",
              options: [
                { value: "active", label: "Active" },
                { value: "inactive", label: "Inactive" },
              ],
            },
          ]}
        />
      </div>
      <div className="mt-5 grid items-start gap-6 lg:grid-cols-[minmax(0,1fr)_380px]">
        <section aria-label="Vehicle list" className="overflow-x-auto rounded-xl bg-card shadow-card">
          {shown.length > 0 ? (
            <VehiclesTable vehicles={shown} selectedId={mode === "edit" ? (sp.id ?? null) : null} />
          ) : all.length === 0 && !filtered ? (
            <EmptyState
              icon={Truck}
              title="No vehicles yet"
              description="Add your vans and trucks, with their capacity and shift, so routes can be planned for them."
            />
          ) : (
            <EmptyState
              icon={Truck}
              title="No vehicles match"
              description="Try another search or filter."
              action={
                <Button asChild variant="outline">
                  <Link href={pageHref("/vehicles", sp, { q: null, type: null, status: null })}>
                    Clear filters
                  </Link>
                </Button>
              }
            />
          )}
        </section>
        <VehiclePanel
          mode={mode}
          vehicle={selected}
          depots={depots}
          drivers={drivers}
          types={types}
          defaultDepotId={depot?.id ?? null}
          canDelete={me.user.role === "org_admin"}
        />
      </div>
    </>
  );
}
