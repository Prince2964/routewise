// GET /api/plans/{planId}/progress (#17): the drivers' progress on a plan, for the Route
// Planner to poll instead of reloading the whole plan. The browser can't call the API (it has no
// token), so this passes the request through with the session's token, and passes the ETag both
// ways: an unchanged plan costs an empty 304.
import { type NextRequest, NextResponse } from "next/server";

import { apiUrl } from "@/lib/api";
import { ACCESS_COOKIE } from "@/lib/auth/cookies";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function problem(status: number, code: string, message: string) {
  return NextResponse.json({ error: { code, message, requestId: null } }, { status });
}

export async function GET(request: NextRequest, ctx: { params: Promise<{ planId: string }> }) {
  const { planId } = await ctx.params;
  if (!UUID.test(planId)) return problem(404, "not_found", "No such plan.");
  const token = request.cookies.get(ACCESS_COOKIE)?.value;
  if (!token) return problem(401, "session_expired", "Sign in again.");

  const headers: Record<string, string> = { accept: "application/json", authorization: `Bearer ${token}` };
  const etag = request.headers.get("if-none-match");
  if (etag) headers["if-none-match"] = etag;
  let res: Response;
  try {
    res = await fetch(`${apiUrl()}/v1/plans/${planId}/progress`, { headers, cache: "no-store" });
  } catch {
    return problem(503, "api_unavailable", "Can't reach the API right now.");
  }
  const out = new NextResponse(res.status === 304 ? null : await res.text(), { status: res.status });
  out.headers.set("cache-control", "private, no-cache");
  for (const name of ["etag", "content-type"]) {
    const value = res.headers.get(name);
    if (value) out.headers.set(name, value);
  }
  return out;
}
