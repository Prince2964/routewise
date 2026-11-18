// GET /api/auth/refresh?next=/path: rotate the session and go back to `next`, or to /login.
// The proxy sends page requests here when the access cookie has expired. The refresh cookie is
// scoped to /api/auth, so it is never sent with ordinary page requests.
//
// POST /api/auth/refresh: the same rotation without a redirect (204, or 401 when the user must
// sign in again). Forms call it when a server action reports an expired session, then retry.
import { NextResponse, type NextRequest } from "next/server";
import type { AuthResponse } from "@routewise/shared";

import { api, clientIpOf } from "@/lib/api";
import { CSRF_COOKIE, REFRESH_COOKIE } from "@/lib/auth/cookies";
import { clearSession, errorJson, setSession } from "@/lib/auth/responses";
import { csrfProblem, safeNext } from "@/lib/auth/security";

async function rotate(request: NextRequest): Promise<AuthResponse | null> {
  const refreshToken = request.cookies.get(REFRESH_COOKIE)?.value;
  if (!refreshToken) return null;
  try {
    return await api<AuthResponse>("/v1/auth/refresh", {
      method: "POST",
      body: { refreshToken },
      clientIp: clientIpOf(request),
    });
  } catch {
    return null; // expired, revoked or reused
  }
}

export async function POST(request: NextRequest) {
  if (csrfProblem(request, request.cookies.get(CSRF_COOKIE)?.value)) {
    return errorJson(403, "csrf_failed", "Your session expired. Refresh the page and try again.");
  }
  const auth = await rotate(request);
  if (!auth) {
    const res = errorJson(401, "session_expired", "Sign in again.");
    clearSession(res);
    return res;
  }
  const res = new NextResponse(null, { status: 204 });
  setSession(res, auth);
  return res;
}

export async function GET(request: NextRequest) {
  const next = safeNext(request.nextUrl.searchParams.get("next"));
  const loginUrl = new URL(`/login?next=${encodeURIComponent(next)}`, request.url);
  const auth = await rotate(request);
  if (auth) {
    const res = NextResponse.redirect(new URL(next, request.url));
    setSession(res, auth);
    return res;
  }
  const res = NextResponse.redirect(loginUrl);
  clearSession(res);
  return res;
}
