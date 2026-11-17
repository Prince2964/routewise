// Session cookie names and options. Tokens live only in httpOnly cookies set by the Next server;
// browser JavaScript never sees them (#28).

export const ACCESS_COOKIE = "rw_access";
export const REFRESH_COOKIE = "rw_refresh";
export const CSRF_COOKIE = "rw_csrf";
export const CSRF_HEADER = "x-csrf-token";

/** The refresh cookie is only sent to the auth route handlers, not with every page request. */
export const REFRESH_PATH = "/api/auth";
export const REFRESH_MAX_AGE_S = 30 * 24 * 3600; // matches the API's REFRESH_TOKEN_TTL_S default

export type CookieOptions = {
  httpOnly: boolean;
  sameSite: "lax";
  secure: boolean;
  path: string;
  maxAge: number;
};

/** Secure cookies in production builds. (Browsers treat http://localhost as secure, so local
 * production runs and end-to-end tests still work.) */
export function isProd(): boolean {
  return process.env.NODE_ENV === "production";
}

export function accessCookie(maxAgeS: number): CookieOptions {
  return { httpOnly: true, sameSite: "lax", secure: isProd(), path: "/", maxAge: maxAgeS };
}

export function refreshCookie(): CookieOptions {
  return {
    httpOnly: true,
    sameSite: "lax",
    secure: isProd(),
    path: REFRESH_PATH,
    maxAge: REFRESH_MAX_AGE_S,
  };
}

/** Readable by our own scripts (double-submit CSRF), never by other sites. */
export function csrfCookie(): CookieOptions {
  return { httpOnly: false, sameSite: "lax", secure: isProd(), path: "/", maxAge: 24 * 3600 };
}
