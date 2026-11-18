"use client";

import type { Driver, Vehicle } from "@routewise/shared";
import { Pencil, Phone, Truck, UsersRound } from "lucide-react";
import Link from "next/link";

import { deleteDriver, saveDriver } from "@/app/(app)/(content)/drivers/actions";
import { ActiveBadge } from "@/components/fleet/active-badge";
import { DriverForm } from "@/components/fleet/driver-form";
import { SidePanel } from "@/components/fleet/side-panel";
import { Button } from "@/components/ui/button";
import { formatDate, formatPhone } from "@/lib/format";
import { initials } from "@/lib/initials";
import { useHrefWith } from "@/lib/use-href";

/** The selected driver: details (with Edit and Call), or the add/edit form. */
export function DriverPanel({
  mode,
  driver,
  vehicles,
  canDelete,
}: {
  mode: "new" | "edit" | "view" | null;
  driver: Driver | null;
  vehicles: Vehicle[];
  canDelete: boolean;
}) {
  const hrefWith = useHrefWith();
  const title =
    mode === "new" ? "Add driver" : mode === "edit" ? "Edit driver" : (driver?.name ?? "Driver");
  return (
    <SidePanel
      open={mode !== null}
      title={title}
      showTitle={mode !== "view"}
      closeHref={hrefWith({ id: null, new: null, edit: null })}
      placeholder={
        <div className="flex flex-col items-center py-8 text-center">
          <UsersRound aria-hidden className="size-8 text-muted-foreground" />
          <p className="mt-3 text-sm text-muted-foreground">
            Select a driver to see their details, or add a new one.
          </p>
        </div>
      }
    >
      {mode === "view" && driver ? (
        <DriverDetails driver={driver} editHref={hrefWith({ edit: "1" })} />
      ) : mode === "new" || mode === "edit" ? (
        <DriverForm
          key={driver?.id ?? "new"}
          driver={mode === "edit" ? driver : null}
          vehicles={vehicles}
          canDelete={canDelete}
          save={saveDriver}
          remove={deleteDriver}
        />
      ) : null}
    </SidePanel>
  );
}

function DriverDetails({ driver, editHref }: { driver: Driver; editHref: string }) {
  const v = driver.defaultVehicle;
  return (
    <div className="flex flex-col">
      <div className="flex items-center gap-4">
        <span
          aria-hidden
          className="flex size-14 shrink-0 items-center justify-center rounded-xl bg-brand text-lg font-bold text-white"
        >
          {initials(driver.name)}
        </span>
        <div className="min-w-0">
          <h2 className="truncate text-xl font-bold tracking-[-0.01em]">{driver.name}</h2>
          <p className="font-mono text-[13px] text-muted-foreground">{formatPhone(driver.phone)}</p>
          {v ? (
            <p className="mt-0.5 flex items-center gap-1.5 text-sm text-muted-foreground">
              <Truck aria-hidden className="size-4" />
              <span className="font-mono text-[13px]">{v.registrationNumber}</span>
              {v.vehicleType ? <span>· {v.vehicleType}</span> : null}
            </p>
          ) : null}
        </div>
      </div>

      <h3 className="mt-6 border-t border-border pt-5 text-xs font-semibold tracking-wide text-muted-foreground uppercase">
        Details
      </h3>
      <dl className="mt-3 grid grid-cols-[110px_1fr] gap-y-2.5 text-sm">
        <dt className="text-muted-foreground">Status</dt>
        <dd>
          <ActiveBadge active={driver.isActive} />
        </dd>
        <dt className="text-muted-foreground">Login</dt>
        <dd>phone + OTP</dd>
        <dt className="text-muted-foreground">Licence</dt>
        <dd className="font-mono text-[13px]">{driver.licenceNumber ?? "—"}</dd>
        <dt className="text-muted-foreground">Joined</dt>
        <dd>{formatDate(driver.createdAt)}</dd>
        <dt className="text-muted-foreground">Depot</dt>
        <dd>{driver.depot?.name ?? "—"}</dd>
      </dl>

      <div className="mt-6 grid grid-cols-2 gap-3">
        <Button asChild variant="outline" className="h-10">
          <Link href={editHref}>
            <Pencil aria-hidden />
            Edit
          </Link>
        </Button>
        {driver.phone ? (
          <Button asChild variant="outline" className="h-10">
            <a href={`tel:${driver.phone}`}>
              <Phone aria-hidden />
              Call
            </a>
          </Button>
        ) : null}
      </div>
    </div>
  );
}
