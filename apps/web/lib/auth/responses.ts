import { NextResponse } from "next/server";
import type { ApiError, AuthResponse } from "@routewise/shared";

import {
  ACCESS_COOKIE,
  REFRESH_COOKIE,
  REFRESH_PATH,
  accessCookie,
  refreshCookie,
} from "./cookies";

/** Same JSON shape as the API's errors (ApiError in packages/shared). */
export function errorJson(
  status: number,
  code: string,
  message: string,
  retryAfter?: string | null,
): NextResponse<ApiError> {
  const res = NextResponse.json<ApiError>({ error: { code, message, requestId: null } }, { status });
  if (retryAfter) res.headers.set("retry-after", retryAfter);
  return res;
}

export function setSession(res: NextResponse, auth: AuthResponse): void {
  res.cookies.set(ACCESS_COOKIE, auth.accessToken, accessCookie(auth.expiresIn));
  res.cookies.set(REFRESH_COOKIE, auth.refreshToken, refreshCookie());
}

export function clearSession(res: NextResponse): void {
  res.cookies.set(ACCESS_COOKIE, "", { ...accessCookie(0), maxAge: 0 });
  res.cookies.set(REFRESH_COOKIE, "", { ...refreshCookie(), path: REFRESH_PATH, maxAge: 0 });
}
