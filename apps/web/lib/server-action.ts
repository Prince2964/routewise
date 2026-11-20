// Calls the API from a server action as the signed-in user. Never throws for API errors:
// the result goes back to the form, which shows field errors or a toast.
import "server-only";

import type { ApiError } from "@routewise/shared";
import { cookies } from "next/headers";

import { type ActionResult, fieldErrorsOf } from "@/lib/action-result";
import { apiUrl } from "@/lib/api";
import { ACCESS_COOKIE } from "@/lib/auth/cookies";

export const SESSION_EXPIRED: ActionResult<never> = {
  ok: false,
  code: "session_expired",
  message: "Your session expired.",
  fieldErrors: {},
};

export async function callApi<T>(
  method: "GET" | "POST" | "PUT" | "PATCH" | "DELETE",
  path: string,
  body?: unknown,
): Promise<ActionResult<T>> {
  const token = (await cookies()).get(ACCESS_COOKIE)?.value;
  if (!token) return SESSION_EXPIRED;
  let res: Response;
  try {
    res = await fetch(`${apiUrl()}${path}`, {
      method,
      headers: {
        accept: "application/json",
        authorization: `Bearer ${token}`,
        ...(body === undefined ? {} : { "content-type": "application/json" }),
      },
      body: body === undefined ? undefined : JSON.stringify(body),
      cache: "no-store",
    });
  } catch {
    return {
      ok: false,
      code: "service_unavailable",
      message: "Can't reach RouteWise right now. Try again.",
      fieldErrors: {},
    };
  }
  if (res.status === 401) return SESSION_EXPIRED;
  const data = res.status === 204 ? null : ((await res.json().catch(() => null)) as unknown);
  if (res.ok) return { ok: true, data: data as T };
  const err = data as ApiError | null;
  return {
    ok: false,
    code: err?.error.code ?? `http_${res.status}`,
    message: err?.error.message ?? "Something went wrong. Try again.",
    fieldErrors: fieldErrorsOf(err),
    ...(err?.error.details?.length ? { details: err.error.details } : {}),
  };
}

/** GET as the signed-in user, for polling from client components (e.g. import progress). */
export function callApiGet<T>(path: string): Promise<ActionResult<T>> {
  return callApi<T>("GET", path);
}
