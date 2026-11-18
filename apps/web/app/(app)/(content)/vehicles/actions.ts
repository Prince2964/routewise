"use server";

import type { Vehicle, VehicleCreate } from "@routewise/shared";
import { revalidatePath } from "next/cache";

import type { ActionResult } from "@/lib/action-result";
import { callApi } from "@/lib/server-action";

function isId(id: string): boolean {
  return /^[0-9a-f-]{36}$/i.test(id);
}

/** Create (id null) or update a vehicle. */
export async function saveVehicle(
  id: string | null,
  body: VehicleCreate,
): Promise<ActionResult<Vehicle>> {
  if (id !== null && !isId(id)) throw new Error("bad id");
  const result = id
    ? await callApi<Vehicle>("PATCH", `/v1/vehicles/${id}`, body)
    : await callApi<Vehicle>("POST", "/v1/vehicles", body);
  if (result.ok) {
    revalidatePath("/vehicles");
    revalidatePath("/drivers"); // default vehicle links show there too
  }
  return result;
}

export async function deleteVehicle(id: string): Promise<ActionResult<null>> {
  if (!isId(id)) throw new Error("bad id");
  const result = await callApi<null>("DELETE", `/v1/vehicles/${id}`);
  if (result.ok) {
    revalidatePath("/vehicles");
    revalidatePath("/drivers");
  }
  return result;
}
