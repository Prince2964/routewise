// GET /api/track/{token} (#18): the customer's tracking page polls this. Public: no session,
// the token is the key. It passes the request to the API with the customer's IP (the API's
// per-IP limit) and never caches.
import { type NextRequest, NextResponse } from "next/server";

import { apiUrl, clientIpOf } from "@/lib/api";

const TOKEN = /^[A-Za-z0-9_-]{22}$/;

function problem(status: number, code: string, message: string) {
  return NextResponse.json(
    { error: { code, message, requestId: null } },
    { status, headers: { "cache-control": "no-store" } },
  );
}

export async function GET(request: NextRequest, ctx: { params: Promise<{ token: string }> }) {
  const { token } = await ctx.params;
  if (!TOKEN.test(token)) return problem(404, "not_found", "No such tracking link.");
  const headers: Record<string, string> = { accept: "application/json" };
  const ip = clientIpOf(request);
  if (ip) headers["x-forwarded-for"] = ip;
  let res: Response;
  try {
    res = await fetch(`${apiUrl()}/v1/track/${token}`, { headers, cache: "no-store" });
  } catch {
    return problem(503, "api_unavailable", "Can't reach RouteWise right now.");
  }
  const out = new NextResponse(await res.text(), { status: res.status });
  out.headers.set("content-type", res.headers.get("content-type") ?? "application/json");
  out.headers.set("cache-control", "no-store");
  out.headers.set("referrer-policy", "no-referrer");
  const retry = res.headers.get("retry-after");
  if (retry) out.headers.set("retry-after", retry);
  return out;
}
