// Signing in with an email and password, for the login and Try the demo route handlers.
import "server-only";

import { NextResponse, type NextRequest } from "next/server";
import type { AuthResponse } from "@routewise/shared";

import { ApiFailure, api, clientIpOf } from "@/lib/api";
import { errorJson, setSession } from "@/lib/auth/responses";
import { CONSOLE_ROLES, DRIVER_MESSAGE } from "@/lib/roles";

/** Signs in through the API and answers with the session cookies and the user (console roles only). */
export async function signIn(request: NextRequest, email: string, password: string): Promise<NextResponse> {
  let auth: AuthResponse;
  try {
    auth = await api<AuthResponse>("/v1/auth/login", {
      method: "POST",
      body: { email, password },
      clientIp: clientIpOf(request),
    });
  } catch (e) {
    if (e instanceof ApiFailure) return errorJson(e.status, e.code, e.message, e.retryAfter);
    return errorJson(503, "service_unavailable", "Can't reach RouteWise right now. Try again.");
  }

  if (!CONSOLE_ROLES.includes(auth.user.role)) {
    // Don't leave a live session behind for an account that can't use the console.
    await api("/v1/auth/logout", {
      method: "POST",
      body: { refreshToken: auth.refreshToken },
    }).catch(() => undefined);
    return errorJson(403, "driver_account", DRIVER_MESSAGE);
  }

  const res = NextResponse.json({ user: auth.user });
  setSession(res, auth);
  return res;
}
