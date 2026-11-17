// POST /api/auth/logout: revoke the refresh token (#8) and clear the session cookies.
import { NextResponse, type NextRequest } from "next/server";

import { api } from "@/lib/api";
import { CSRF_COOKIE, REFRESH_COOKIE } from "@/lib/auth/cookies";
import { clearSession, errorJson } from "@/lib/auth/responses";
import { csrfProblem } from "@/lib/auth/security";

export async function POST(request: NextRequest) {
  if (csrfProblem(request, request.cookies.get(CSRF_COOKIE)?.value)) {
    return errorJson(403, "csrf_failed", "Your session expired. Refresh the page and try again.");
  }
  const refreshToken = request.cookies.get(REFRESH_COOKIE)?.value;
  if (refreshToken) {
    // Best effort: the cookies are cleared either way.
    await api("/v1/auth/logout", { method: "POST", body: { refreshToken } }).catch(() => undefined);
  }
  const res = new NextResponse(null, { status: 204 });
  clearSession(res);
  return res;
}
