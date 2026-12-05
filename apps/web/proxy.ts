// Runs before every page request (Next 16 "proxy", formerly middleware):
// - no access cookie on a GET -> go through /api/auth/refresh, which rotates the session or sends
//   to /login. Other methods (server actions) pass through: the action reports the expired
//   session and the form refreshes it with POST /api/auth/refresh and retries.
// - makes sure the double-submit CSRF cookie exists
// - passes the current path to server components (x-rw-pathname) for post-refresh redirects
// Pages still verify the session themselves (lib/session.ts); this is not the only check.
// Customers' tracking pages (/t/{token}, #18) are public and get no cookies at all.
import { NextResponse, type NextRequest } from "next/server";

import { ACCESS_COOKIE, CSRF_COOKIE, csrfCookie } from "@/lib/auth/cookies";
import { newCsrfToken } from "@/lib/auth/security";

const PUBLIC_PATHS = ["/login"];

export function proxy(request: NextRequest) {
  const { pathname, search } = request.nextUrl;
  if (pathname.startsWith("/t/")) return NextResponse.next();
  const signedIn = request.cookies.has(ACCESS_COOKIE);
  const isPublic = PUBLIC_PATHS.includes(pathname);

  let res: NextResponse;
  const isRead = request.method === "GET" || request.method === "HEAD";
  if (!isPublic && !signedIn && isRead) {
    const next = encodeURIComponent(pathname + search);
    res = NextResponse.redirect(new URL(`/api/auth/refresh?next=${next}`, request.url));
  } else if (isPublic && signedIn && !request.nextUrl.searchParams.has("error")) {
    res = NextResponse.redirect(new URL("/live-ops", request.url));
  } else {
    const headers = new Headers(request.headers);
    headers.set("x-rw-pathname", pathname + search);
    res = NextResponse.next({ request: { headers } });
  }

  if (!request.cookies.has(CSRF_COOKIE)) {
    res.cookies.set(CSRF_COOKIE, newCsrfToken(), csrfCookie());
  }
  return res;
}

export const config = {
  // Pages only: not the API route handlers, Next internals or static files.
  matcher: ["/((?!api/|_next/static|_next/image|favicon.ico|icon.svg|.*\.(?:svg|png|jpg|webp|ico)$).*)"],
};
