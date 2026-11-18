"use server";

import type { Driver, DriverCreate } from "@routewise/shared";
import { revalidatePath } from "next/cache";

import type { ActionResult } from "@/lib/action-result";
import { callApi } from "@/lib/server-action";

function isId(id: string): boolean {
  return /^[0-9a-f-]{36}$/i.test(id);
}

/** Create (id null) or update a driver. The API creates or updates their OTP login too. */
export async function saveDriver(
  id: string | null,
  body: DriverCreate,
): Promise<ActionResult<Driver>> {
  if (id !== null && !isId(id)) throw new Error("bad id");
  const result = id
    ? await callApi<Driver>("PATCH", `/v1/drivers/${id}`, body)
    : await callApi<Driver>("POST", "/v1/drivers", body);
  if (result.ok) {
    revalidatePath("/drivers");
    revalidatePath("/vehicles");
  }
  return result;
}

export async function deleteDriver(id: string): Promise<ActionResult<null>> {
  if (!isId(id)) throw new Error("bad id");
  const result = await callApi<null>("DELETE", `/v1/drivers/${id}`);
  if (result.ok) {
    revalidatePath("/drivers");
    revalidatePath("/vehicles");
  }
  return result;
}
