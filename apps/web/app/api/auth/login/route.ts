// POST /api/auth/login: email + password -> session cookies. Console roles only.
import { NextResponse, type NextRequest } from "next/server";
import type { AuthResponse } from "@routewise/shared";

import { ApiFailure, api, clientIpOf } from "@/lib/api";
import { CSRF_COOKIE } from "@/lib/auth/cookies";
import { errorJson, setSession } from "@/lib/auth/responses";
import { csrfProblem } from "@/lib/auth/security";
import { CONSOLE_ROLES, DRIVER_MESSAGE } from "@/lib/roles";

export async function POST(request: NextRequest) {
  if (csrfProblem(request, request.cookies.get(CSRF_COOKIE)?.value)) {
    return errorJson(403, "csrf_failed", "Your session expired. Refresh the page and try again.");
  }
  const body = (await request.json().catch(() => null)) as { email?: unknown; password?: unknown };
  if (typeof body?.email !== "string" || typeof body?.password !== "string") {
    return errorJson(422, "validation_error", "Enter your email and password.");
  }

  let auth: AuthResponse;
  try {
    auth = await api<AuthResponse>("/v1/auth/login", {
      method: "POST",
      body: { email: body.email, password: body.password },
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
