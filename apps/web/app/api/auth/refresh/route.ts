// GET /api/auth/refresh?next=/path: rotate the session and go back to `next`, or to /login.
// The proxy sends page requests here when the access cookie has expired. The refresh cookie is
// scoped to /api/auth, so it is never sent with ordinary page requests.
import { NextResponse, type NextRequest } from "next/server";
import type { AuthResponse } from "@routewise/shared";

import { api, clientIpOf } from "@/lib/api";
import { REFRESH_COOKIE } from "@/lib/auth/cookies";
import { clearSession, setSession } from "@/lib/auth/responses";
import { safeNext } from "@/lib/auth/security";

export async function GET(request: NextRequest) {
  const next = safeNext(request.nextUrl.searchParams.get("next"));
  const loginUrl = new URL(`/login?next=${encodeURIComponent(next)}`, request.url);
  const refreshToken = request.cookies.get(REFRESH_COOKIE)?.value;

  if (refreshToken) {
    try {
      const auth = await api<AuthResponse>("/v1/auth/refresh", {
        method: "POST",
        body: { refreshToken },
        clientIp: clientIpOf(request),
      });
      const res = NextResponse.redirect(new URL(next, request.url));
      setSession(res, auth);
      return res;
    } catch {
      // Expired, revoked or reused: fall through to a clean sign-in.
    }
  }
  const res = NextResponse.redirect(loginUrl);
  clearSession(res);
  return res;
}
