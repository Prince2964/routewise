import type { Driver, Vehicle } from "@routewise/shared";
import { Plus, UsersRound } from "lucide-react";
import type { Metadata } from "next";
import Link from "next/link";

import { DriverPanel } from "@/components/fleet/driver-panel";
import { DriversTable } from "@/components/fleet/drivers-table";
import { ListToolbar } from "@/components/fleet/list-toolbar";
import { EmptyState } from "@/components/rw/empty-state";
import { PageHeader } from "@/components/rw/page-header";
import { Button } from "@/components/ui/button";
import { plural } from "@/lib/format";
import { type ListParams, listQuery, pageHref } from "@/lib/list-params";
import { apiGet, loadDepots, requireSession } from "@/lib/session";

export const metadata: Metadata = { title: "Drivers" };

export default async function Page({ searchParams }: { searchParams: Promise<ListParams> }) {
  const sp = await searchParams;
  const [me, depots, all, shown, vehicles] = await Promise.all([
    requireSession(),
    loadDepots(),
    apiGet<Driver[]>(`/v1/drivers${listQuery(sp, { depotOnly: true })}`),
    apiGet<Driver[]>(`/v1/drivers${listQuery(sp)}`),
    apiGet<Vehicle[]>("/v1/vehicles"),
  ]);
  const depot = depots.find((d) => d.id === sp.depot) ?? null;
  const selected = sp.id
    ? (all.find((d) => d.id === sp.id) ?? shown.find((d) => d.id === sp.id) ?? null)
    : null;
  const mode = sp.new ? "new" : selected ? (sp.edit ? "edit" : "view") : null;
  const active = all.filter((d) => d.isActive).length;
  const filtered = Boolean(sp.q || sp.status);

  return (
    <>
      <PageHeader
        title="Drivers"
        subtitle={[plural(all.length, "driver"), `${active} active`, depot?.name]
          .filter(Boolean)
          .join(" · ")}
        actions={
          <Button asChild>
            <Link href={pageHref("/drivers", sp, { new: "1", id: null, edit: null })}>
              <Plus aria-hidden />
              Add driver
            </Link>
          </Button>
        }
      />
      <div className="mt-6">
        <ListToolbar
          searchLabel="Search name or phone"
          filters={[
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
        <section aria-label="Driver list" className="overflow-x-auto rounded-xl bg-card shadow-card">
          {shown.length > 0 ? (
            <DriversTable drivers={shown} selectedId={selected?.id ?? null} />
          ) : all.length === 0 && !filtered ? (
            <EmptyState
              icon={UsersRound}
              title="No drivers yet"
              description="Add your drivers with their phone numbers. They sign in to the RouteWise driver app with an OTP sent to that number."
            />
          ) : (
            <EmptyState
              icon={UsersRound}
              title="No drivers match"
              description="Try another search or filter."
              action={
                <Button asChild variant="outline">
                  <Link href={pageHref("/drivers", sp, { q: null, status: null })}>Clear filters</Link>
                </Button>
              }
            />
          )}
        </section>
        <DriverPanel
          mode={mode}
          driver={selected}
          vehicles={vehicles}
          canDelete={me.user.role === "org_admin"}
        />
      </div>
    </>
  );
}
