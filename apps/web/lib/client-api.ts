// Browser-side calls to our own Next route handlers (never to the API directly).
import { CSRF_COOKIE, CSRF_HEADER } from "@/lib/auth/cookies";

export function readCookie(name: string): string | undefined {
  if (typeof document === "undefined") return undefined;
  const hit = document.cookie.split("; ").find((c) => c.startsWith(`${name}=`));
  return hit ? decodeURIComponent(hit.slice(name.length + 1)) : undefined;
}

/** POST JSON with the double-submit CSRF header. */
export function postJson(url: string, body: unknown): Promise<Response> {
  return fetch(url, {
    method: "POST",
    headers: {
      "content-type": "application/json",
      [CSRF_HEADER]: readCookie(CSRF_COOKIE) ?? "",
    },
    body: JSON.stringify(body),
    credentials: "same-origin",
  });
}
