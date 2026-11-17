// CSRF and redirect checks for the auth route handlers.
import { CSRF_COOKIE, CSRF_HEADER } from "./cookies";

/**
 * Double-submit CSRF check plus an Origin check. A cross-site page can neither read our
 * rw_csrf cookie (to copy it into the header) nor send a matching Origin.
 */
export function csrfProblem(request: Request, csrfCookieValue: string | undefined): string | null {
  const origin = request.headers.get("origin");
  const host = request.headers.get("x-forwarded-host") ?? request.headers.get("host");
  if (!origin || !host) return "missing Origin";
  let originHost: string;
  try {
    originHost = new URL(origin).host;
  } catch {
    return "bad Origin";
  }
  if (originHost !== host) return "cross-origin request";
  const header = request.headers.get(CSRF_HEADER);
  if (!csrfCookieValue || !header || header !== csrfCookieValue) return "CSRF token mismatch";
  return null;
}

/** Only same-site relative paths, so `?next=` can't be used as an open redirect. */
export function safeNext(next: string | null | undefined, fallback = "/live-ops"): string {
  if (!next || !next.startsWith("/") || next.startsWith("//") || next.startsWith("/\\")) {
    return fallback;
  }
  if (next.startsWith("/api/") || next === "/login" || next.startsWith("/login?")) return fallback;
  return next;
}

export function newCsrfToken(): string {
  const bytes = new Uint8Array(24);
  crypto.getRandomValues(bytes);
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

export { CSRF_COOKIE };
