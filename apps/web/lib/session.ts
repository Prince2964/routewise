// The signed-in user for server components. Verifies the session with the API on every
// render (the proxy alone is not trusted for auth).
import "server-only";

import type { Depot, MeResponse } from "@routewise/shared";
import { cookies, headers } from "next/headers";
import { redirect } from "next/navigation";
import { cache } from "react";

import { ApiFailure, api } from "@/lib/api";
import { ACCESS_COOKIE } from "@/lib/auth/cookies";
import { safeNext } from "@/lib/auth/security";
import { CONSOLE_ROLES } from "@/lib/roles";

async function refreshUrl(): Promise<string> {
  const here = safeNext((await headers()).get("x-rw-pathname"));
  return `/api/auth/refresh?next=${encodeURIComponent(here)}`;
}

/** GET from the API as the signed-in user, for server components. An expired or missing
 * session goes through the refresh round-trip and comes back to this page. */
export async function apiGet<T>(path: string): Promise<T> {
  const token = (await cookies()).get(ACCESS_COOKIE)?.value;
  if (!token) redirect(await refreshUrl());
  try {
    return await api<T>(path, { token });
  } catch (e) {
    if (e instanceof ApiFailure && e.status === 401) redirect(await refreshUrl());
    throw e;
  }
}

/** Cached per request, so nested layouts and pages share one /v1/me call. */
export const requireSession = cache(loadSession);

async function loadSession(): Promise<MeResponse> {
  const token = (await cookies()).get(ACCESS_COOKIE)?.value;
  const viaRefresh = await refreshUrl();
  if (!token) redirect(viaRefresh);

  let me: MeResponse;
  try {
    me = await api<MeResponse>("/v1/me", { token });
  } catch (e) {
    if (e instanceof ApiFailure && e.status === 401) redirect(viaRefresh);
    throw e;
  }
  if (!CONSOLE_ROLES.includes(me.user.role)) redirect("/login?error=driver_account");
  return me;
}

/** The org's depots (for the depot select and forms), cached per request. */
export const loadDepots = cache((): Promise<Depot[]> => apiGet<Depot[]>("/v1/depots"));
