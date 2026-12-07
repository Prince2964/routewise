// Redirects from route handlers go to a path on this site, sent as a relative Location. The
// browser resolves it against the address it used (https://DOMAIN behind Caddy), so the
// internal bind address that `request.url` carries in the container (http://0.0.0.0:3000) never
// reaches it, and no forwarded header has to be trusted. The proxy's redirects are relative
// already (Next makes them so).
import { NextResponse } from "next/server";

export function redirectTo(path: string, status: 302 | 303 | 307 = 307): NextResponse {
  if (!path.startsWith("/") || path.startsWith("//") || path.startsWith("/\\")) {
    throw new Error(`redirectTo needs a path on this site, got ${JSON.stringify(path)}`);
  }
  return new NextResponse(null, { status, headers: { Location: path } });
}
