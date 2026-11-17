// The signed-in user for server components. Verifies the session with the API on every
// render (the proxy alone is not trusted for auth).
import "server-only";

import type { MeResponse } from "@routewise/shared";
import { cookies, headers } from "next/headers";
import { redirect } from "next/navigation";
import { cache } from "react";

import { ApiFailure, api } from "@/lib/api";
import { ACCESS_COOKIE } from "@/lib/auth/cookies";
import { safeNext } from "@/lib/auth/security";
import { CONSOLE_ROLES } from "@/lib/roles";

/** Cached per request, so nested layouts and pages share one /v1/me call. */
export const requireSession = cache(loadSession);

async function loadSession(): Promise<MeResponse> {
  const token = (await cookies()).get(ACCESS_COOKIE)?.value;
  const here = safeNext((await headers()).get("x-rw-pathname"));
  const viaRefresh = `/api/auth/refresh?next=${encodeURIComponent(here)}`;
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
