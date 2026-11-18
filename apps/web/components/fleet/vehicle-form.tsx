"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import {
  type DepotRef,
  type Driver,
  type Vehicle,
  type VehicleCreate,
  checkRegistration,
} from "@routewise/shared";
import { Loader2, TriangleAlert } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useForm, useWatch } from "react-hook-form";
import { toast } from "sonner";
import { z } from "zod";

import { DeleteButton } from "@/components/fleet/delete-button";
import { Button } from "@/components/ui/button";
import {
  Form,
  FormControl,
  FormDescription,
  FormField,
  FormItem,
  FormLabel,
  FormMessage,
} from "@/components/ui/form";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import type { ActionResult } from "@/lib/action-result";
import { clock, parseClock } from "@/lib/format";
import { runAction } from "@/lib/run-action";
import { useHrefWith } from "@/lib/use-href";

const NONE = "none";
const wholeNumber = z.string().trim().regex(/^\d{1,7}$/, "Enter a whole number");

const schema = z
  .object({
    registrationNumber: z.string().superRefine((v, ctx) => {
      const r = checkRegistration(v);
      if (!r.ok) ctx.addIssue({ code: "custom", message: r.error });
    }),
    vehicleType: z.string().max(60),
    capacity: wholeNumber,
    capacityKg: z.union([z.literal(""), wholeNumber]),
    depotId: z.string(),
    shiftStart: z.string().refine((v) => parseClock(v) !== null, "Use HH:MM, e.g. 08:00"),
    shiftEnd: z.string().refine((v) => parseClock(v) !== null, "Use HH:MM, e.g. 20:00"),
    defaultDriverId: z.string(),
    isActive: z.boolean(),
  })
  .refine(
    (v) => {
      const s = parseClock(v.shiftStart);
      const e = parseClock(v.shiftEnd);
      return s === null || e === null || s < e;
    },
    { path: ["shiftEnd"], message: "The shift must end after it starts" },
  );
type Values = z.infer<typeof schema>;

/** API field names -> form field names. */
const FIELD: Record<string, keyof Values> = {
  registrationNumber: "registrationNumber",
  vehicleType: "vehicleType",
  capacity: "capacity",
  capacityKg: "capacityKg",
  depotId: "depotId",
  shiftStartS: "shiftStart",
  shiftEndS: "shiftEnd",
  defaultDriverId: "defaultDriverId",
};

export const VEHICLE_TYPES = [
  "Tata Ace Gold",
  "Mahindra Supro",
  "Ashok Leyland Dost+",
  "Piaggio Ape e-Xtra (EV)",
  "Maruti Super Carry",
  "Two-wheeler",
];

export function toBody(v: Values): VehicleCreate {
  return {
    registrationNumber: v.registrationNumber,
    vehicleType: v.vehicleType.trim() || null,
    capacity: Number(v.capacity),
    capacityKg: v.capacityKg === "" ? null : Number(v.capacityKg),
    depotId: v.depotId === NONE ? null : v.depotId,
    shiftStartS: parseClock(v.shiftStart) as number,
    shiftEndS: parseClock(v.shiftEnd) as number,
    defaultDriverId: v.defaultDriverId === NONE ? null : v.defaultDriverId,
    isActive: v.isActive,
  };
}

export function VehicleForm({
  vehicle,
  depots,
  drivers,
  types,
  defaultDepotId,
  canDelete,
  save,
  remove,
}: {
  vehicle: Vehicle | null;
  depots: DepotRef[];
  /** Drivers to choose the default driver from. */
  drivers: Driver[];
  types: string[];
  defaultDepotId?: string | null;
  canDelete: boolean;
  save: (id: string | null, body: VehicleCreate) => Promise<ActionResult<Vehicle>>;
  remove: (id: string) => Promise<ActionResult<null>>;
}) {
  const router = useRouter();
  const hrefWith = useHrefWith();
  const closeHref = hrefWith({ id: null, new: null });
  const form = useForm<Values>({
    resolver: zodResolver(schema),
    defaultValues: {
      registrationNumber: vehicle?.registrationNumber ?? "",
      vehicleType: vehicle?.vehicleType ?? "",
      capacity: vehicle ? String(vehicle.capacity) : "",
      capacityKg: vehicle?.capacityKg != null ? String(vehicle.capacityKg) : "",
      depotId: vehicle ? (vehicle.depot?.id ?? NONE) : (defaultDepotId ?? NONE),
      shiftStart: clock(vehicle?.shiftStartS ?? 8 * 3600),
      shiftEnd: clock(vehicle?.shiftEndS ?? 20 * 3600),
      defaultDriverId: vehicle?.defaultDriver?.id ?? NONE,
      isActive: vehicle?.isActive ?? true,
    },
  });
  const reg = useWatch({ control: form.control, name: "registrationNumber" });
  const regCheck = reg ? checkRegistration(reg) : null;

  async function onSubmit(values: Values) {
    const result = await runAction(() => save(vehicle?.id ?? null, toBody(values)));
    if (result.ok) {
      toast.success(vehicle ? "Vehicle saved" : "Vehicle added");
      router.push(hrefWith({ id: result.data.id, new: null }));
      return;
    }
    let placed = false;
    for (const [field, message] of Object.entries(result.fieldErrors)) {
      const name = FIELD[field];
      if (name) {
        form.setError(name, { message });
        placed = true;
      }
    }
    if (!placed) form.setError("root", { message: result.message });
  }

  async function onDelete() {
    if (!vehicle) return;
    const result = await runAction(() => remove(vehicle.id));
    if (result.ok) {
      toast.success("Vehicle deleted");
      router.push(closeHref);
    } else {
      toast.error(
        result.code === "in_use"
          ? "This vehicle has routes or tracking history. Turn off Active instead."
          : result.message,
      );
    }
  }

  const driverOptions = drivers.filter((d) => d.isActive || d.id === vehicle?.defaultDriver?.id);
  const submitting = form.formState.isSubmitting;
  const rootError = form.formState.errors.root?.message;

  return (
    <Form {...form}>
      <form onSubmit={form.handleSubmit(onSubmit)} noValidate className="flex flex-col gap-5">
        {rootError ? (
          <p role="alert" className="rounded-lg bg-status-failed-bg px-3 py-2 text-sm text-status-failed">
            {rootError}
          </p>
        ) : null}

        <FormField
          control={form.control}
          name="registrationNumber"
          render={({ field }) => (
            <FormItem>
              <FormLabel>Registration number</FormLabel>
              <FormControl>
                <Input autoComplete="off" spellCheck={false} className="h-10 uppercase" {...field} />
              </FormControl>
              {regCheck?.ok && regCheck.unusual ? (
                <p
                  role="status"
                  className="flex items-center gap-1.5 text-sm text-status-delayed"
                  data-testid="registration-warning"
                >
                  <TriangleAlert aria-hidden className="size-4 shrink-0" />
                  Unusual format — please double-check
                </p>
              ) : regCheck?.ok && regCheck.value !== reg ? (
                <FormDescription>Saved as {regCheck.value}</FormDescription>
              ) : (
                <FormDescription>Format: DL-1LA-1120</FormDescription>
              )}
              <FormMessage />
            </FormItem>
          )}
        />

        <FormField
          control={form.control}
          name="vehicleType"
          render={({ field }) => (
            <FormItem>
              <FormLabel>Type</FormLabel>
              <FormControl>
                <Input list="vehicle-types" autoComplete="off" className="h-10" {...field} />
              </FormControl>
              <datalist id="vehicle-types">
                {[...new Set([...types, ...VEHICLE_TYPES])].map((t) => (
                  <option key={t} value={t} />
                ))}
              </datalist>
              <FormMessage />
            </FormItem>
          )}
        />

        <div className="grid grid-cols-2 gap-3">
          <FormField
            control={form.control}
            name="capacity"
            render={({ field }) => (
              <FormItem>
                <FormLabel>Capacity units</FormLabel>
                <FormControl>
                  <Input inputMode="numeric" className="h-10" {...field} />
                </FormControl>
                <FormMessage />
              </FormItem>
            )}
          />
          <FormField
            control={form.control}
            name="capacityKg"
            render={({ field }) => (
              <FormItem>
                <FormLabel>Capacity kg</FormLabel>
                <FormControl>
                  <Input inputMode="numeric" placeholder="Optional" className="h-10" {...field} />
                </FormControl>
                <FormMessage />
              </FormItem>
            )}
          />
        </div>

        <FormField
          control={form.control}
          name="depotId"
          render={({ field }) => (
            <FormItem>
              <FormLabel>Depot</FormLabel>
              <Select value={field.value} onValueChange={field.onChange}>
                <FormControl>
                  <SelectTrigger className="h-10 w-full">
                    <SelectValue />
                  </SelectTrigger>
                </FormControl>
                <SelectContent>
                  <SelectItem value={NONE}>No depot</SelectItem>
                  {depots.map((d) => (
                    <SelectItem key={d.id} value={d.id}>
                      {d.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              <FormMessage />
            </FormItem>
          )}
        />

        <div className="grid grid-cols-2 gap-3">
          <FormField
            control={form.control}
            name="shiftStart"
            render={({ field }) => (
              <FormItem>
                <FormLabel>Shift start</FormLabel>
                <FormControl>
                  <Input inputMode="numeric" placeholder="08:00" className="h-10 tabular-nums" {...field} />
                </FormControl>
                <FormMessage />
              </FormItem>
            )}
          />
          <FormField
            control={form.control}
            name="shiftEnd"
            render={({ field }) => (
              <FormItem>
                <FormLabel>Shift end</FormLabel>
                <FormControl>
                  <Input inputMode="numeric" placeholder="20:00" className="h-10 tabular-nums" {...field} />
                </FormControl>
                <FormMessage />
              </FormItem>
            )}
          />
        </div>

        <FormField
          control={form.control}
          name="defaultDriverId"
          render={({ field }) => (
            <FormItem>
              <FormLabel>Default driver</FormLabel>
              <Select value={field.value} onValueChange={field.onChange}>
                <FormControl>
                  <SelectTrigger className="h-10 w-full">
                    <SelectValue />
                  </SelectTrigger>
                </FormControl>
                <SelectContent>
                  <SelectItem value={NONE}>No default driver</SelectItem>
                  {driverOptions.map((d) => (
                    <SelectItem key={d.id} value={d.id}>
                      {d.name}
                      {d.defaultVehicle && d.defaultVehicle.id !== vehicle?.id
                        ? ` · now ${d.defaultVehicle.registrationNumber ?? "another vehicle"}`
                        : ""}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              <FormMessage />
            </FormItem>
          )}
        />

        <FormField
          control={form.control}
          name="isActive"
          render={({ field }) => (
            <FormItem className="flex flex-row items-center justify-between gap-4 border-t border-border pt-5">
              <div>
                <FormLabel>Active</FormLabel>
                <FormDescription>Available for dispatch and routing</FormDescription>
              </div>
              <FormControl>
                <Switch checked={field.value} onCheckedChange={field.onChange} />
              </FormControl>
            </FormItem>
          )}
        />

        <div className="flex items-center gap-2 border-t border-border pt-5">
          {vehicle && canDelete ? (
            <DeleteButton
              what="vehicle"
              description="Only vehicles that have never been on a route can be deleted. To stop using a vehicle, turn off Active instead."
              onConfirm={onDelete}
            />
          ) : null}
          <div className="ml-auto flex items-center gap-2">
            <Button asChild variant="ghost">
              <Link href={closeHref}>Cancel</Link>
            </Button>
            <Button type="submit" disabled={submitting}>
              {submitting ? <Loader2 aria-hidden className="animate-spin" /> : null}
              {vehicle ? "Save changes" : "Add vehicle"}
            </Button>
          </div>
        </div>
      </form>
    </Form>
  );
}
