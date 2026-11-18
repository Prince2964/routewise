"use client";

import type { DepotRef, Driver, Vehicle } from "@routewise/shared";
import { Truck } from "lucide-react";

import { deleteVehicle, saveVehicle } from "@/app/(app)/(content)/vehicles/actions";
import { SidePanel } from "@/components/fleet/side-panel";
import { VehicleForm } from "@/components/fleet/vehicle-form";
import { useHrefWith } from "@/lib/use-href";

export function VehiclePanel({
  mode,
  vehicle,
  depots,
  drivers,
  types,
  defaultDepotId,
  canDelete,
}: {
  mode: "new" | "edit" | null;
  vehicle: Vehicle | null;
  depots: DepotRef[];
  drivers: Driver[];
  types: string[];
  defaultDepotId: string | null;
  canDelete: boolean;
}) {
  const hrefWith = useHrefWith();
  const title = mode === "new" ? "Add vehicle" : "Edit vehicle";
  const description =
    mode === "edit" && vehicle
      ? [vehicle.registrationNumber, vehicle.depot?.name].filter(Boolean).join(" · ")
      : undefined;
  return (
    <SidePanel
      open={mode !== null}
      title={title}
      description={description}
      closeHref={hrefWith({ id: null, new: null })}
      placeholder={
        <div className="flex flex-col items-center py-8 text-center">
          <Truck aria-hidden className="size-8 text-muted-foreground" />
          <p className="mt-3 text-sm text-muted-foreground">
            Select a vehicle to edit it, or add a new one.
          </p>
        </div>
      }
    >
      {mode ? (
        <VehicleForm
          // Remount when switching rows, so the form resets to that vehicle.
          key={vehicle?.id ?? "new"}
          vehicle={mode === "edit" ? vehicle : null}
          depots={depots}
          drivers={drivers}
          types={types}
          defaultDepotId={defaultDepotId}
          canDelete={canDelete}
          save={saveVehicle}
          remove={deleteVehicle}
        />
      ) : null}
    </SidePanel>
  );
}
