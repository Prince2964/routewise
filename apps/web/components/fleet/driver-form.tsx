"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import type { Driver, DriverCreate, Vehicle } from "@routewise/shared";
import { Loader2 } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useForm } from "react-hook-form";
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
import { formatPhone } from "@/lib/format";
import { runAction } from "@/lib/run-action";
import { useHrefWith } from "@/lib/use-href";

const NONE = "none";

/** A quick client-side check; the API normalizes and decides (+91 is the default). */
export function looksLikePhone(v: string): boolean {
  const digits = v.replace(/[\s\-().]/g, "");
  return /^(\+|00)?\d{10,15}$/.test(digits) || /^0?[6-9]\d{9}$/.test(digits);
}

const schema = z.object({
  name: z.string().trim().min(1, "Enter a name").max(100),
  phone: z
    .string()
    .trim()
    .min(1, "Enter a phone number")
    .refine(looksLikePhone, "Enter a 10-digit mobile number"),
  licenceNumber: z.string().max(30),
  defaultVehicleId: z.string(),
  isActive: z.boolean(),
});
type Values = z.infer<typeof schema>;

const FIELD: Record<string, keyof Values> = {
  name: "name",
  phone: "phone",
  licenceNumber: "licenceNumber",
  defaultVehicleId: "defaultVehicleId",
};

export function DriverForm({
  driver,
  vehicles,
  canDelete,
  save,
  remove,
}: {
  driver: Driver | null;
  /** Vehicles to choose the default vehicle from. */
  vehicles: Vehicle[];
  canDelete: boolean;
  save: (id: string | null, body: DriverCreate) => Promise<ActionResult<Driver>>;
  remove: (id: string) => Promise<ActionResult<null>>;
}) {
  const router = useRouter();
  const hrefWith = useHrefWith();
  const closeHref = driver ? hrefWith({ edit: null }) : hrefWith({ new: null, id: null });
  const form = useForm<Values>({
    resolver: zodResolver(schema),
    defaultValues: {
      name: driver?.name ?? "",
      phone: formatPhone(driver?.phone) || "",
      licenceNumber: driver?.licenceNumber ?? "",
      defaultVehicleId: driver?.defaultVehicle?.id ?? NONE,
      isActive: driver?.isActive ?? true,
    },
  });

  async function onSubmit(values: Values) {
    const body: DriverCreate = {
      name: values.name.trim(),
      phone: values.phone.trim(),
      licenceNumber: values.licenceNumber.trim() || null,
      defaultVehicleId: values.defaultVehicleId === NONE ? null : values.defaultVehicleId,
      isActive: values.isActive,
    };
    const result = await runAction(() => save(driver?.id ?? null, body));
    if (result.ok) {
      toast.success(driver ? "Driver saved" : "Driver added");
      router.push(hrefWith({ id: result.data.id, new: null, edit: null }));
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
    if (!driver) return;
    const result = await runAction(() => remove(driver.id));
    if (result.ok) {
      toast.success("Driver deleted");
      router.push(hrefWith({ id: null, edit: null }));
    } else {
      toast.error(
        result.code === "in_use"
          ? "This driver has routes or tracking history. Turn off Active instead."
          : result.message,
      );
    }
  }

  const vehicleOptions = vehicles.filter(
    (v) => v.isActive || v.id === driver?.defaultVehicle?.id,
  );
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
          name="name"
          render={({ field }) => (
            <FormItem>
              <FormLabel>Name</FormLabel>
              <FormControl>
                <Input autoComplete="off" className="h-10" {...field} />
              </FormControl>
              <FormMessage />
            </FormItem>
          )}
        />
        <FormField
          control={form.control}
          name="phone"
          render={({ field }) => (
            <FormItem>
              <FormLabel>Phone</FormLabel>
              <FormControl>
                <Input type="tel" autoComplete="off" placeholder="98110 45521" className="h-10" {...field} />
              </FormControl>
              <FormDescription>
                {driver
                  ? "The driver signs in to the app with this number. Changing it signs them out."
                  : "The driver signs in to the app with this number (+91 if no country code)."}
              </FormDescription>
              <FormMessage />
            </FormItem>
          )}
        />
        <FormField
          control={form.control}
          name="licenceNumber"
          render={({ field }) => (
            <FormItem>
              <FormLabel>Driving licence number</FormLabel>
              <FormControl>
                <Input autoComplete="off" placeholder="Optional" className="h-10 uppercase placeholder:normal-case" {...field} />
              </FormControl>
              <FormMessage />
            </FormItem>
          )}
        />
        <FormField
          control={form.control}
          name="defaultVehicleId"
          render={({ field }) => (
            <FormItem>
              <FormLabel>Default vehicle</FormLabel>
              <Select value={field.value} onValueChange={field.onChange}>
                <FormControl>
                  <SelectTrigger className="h-10 w-full">
                    <SelectValue />
                  </SelectTrigger>
                </FormControl>
                <SelectContent>
                  <SelectItem value={NONE}>No default vehicle</SelectItem>
                  {vehicleOptions.map((v) => (
                    <SelectItem key={v.id} value={v.id}>
                      {v.registrationNumber ?? v.name ?? "Unnamed vehicle"}
                      {v.defaultDriver && v.defaultDriver.id !== driver?.id
                        ? ` · now ${v.defaultDriver.name}`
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
                <FormDescription>
                  Can sign in to the driver app. Turning this off signs them out.
                </FormDescription>
              </div>
              <FormControl>
                <Switch checked={field.value} onCheckedChange={field.onChange} />
              </FormControl>
            </FormItem>
          )}
        />
        <div className="flex items-center gap-2 border-t border-border pt-5">
          {driver && canDelete ? (
            <DeleteButton
              what="driver"
              description="This also deletes their driver-app login. Only drivers who have never driven a route can be deleted; otherwise turn off Active instead."
              onConfirm={onDelete}
            />
          ) : null}
          <div className="ml-auto flex items-center gap-2">
            <Button asChild variant="ghost">
              <Link href={closeHref}>Cancel</Link>
            </Button>
            <Button type="submit" disabled={submitting}>
              {submitting ? <Loader2 aria-hidden className="animate-spin" /> : null}
              {driver ? "Save changes" : "Add driver"}
            </Button>
          </div>
        </div>
      </form>
    </Form>
  );
}
