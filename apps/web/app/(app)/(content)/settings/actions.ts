"use server";

import type { OrgSettings } from "@routewise/shared";
import { revalidatePath } from "next/cache";

import type { ActionResult } from "@/lib/action-result";
import { callApi } from "@/lib/server-action";

/** Retention periods (#88). Org admins only; the API refuses anyone else. */
export async function saveOrgSettings(body: Partial<OrgSettings>): Promise<ActionResult<OrgSettings>> {
  const result = await callApi<OrgSettings>("PATCH", "/v1/org/settings", body);
  if (result.ok) revalidatePath("/settings");
  return result;
}
