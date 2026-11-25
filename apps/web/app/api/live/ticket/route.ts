// POST /api/live/ticket (#17, ADR 0003): a single-use ticket for the live map's WebSocket.
// The browser has no token (it stays in httpOnly cookies), so it can't open an authenticated
// WebSocket to the API itself. It asks here (CSRF-checked, like every browser POST to us), we ask
// the API with the session's token, and the browser connects to `url` with the ticket within
// 30 s. The ticket works once and is bound to the user's org.
import type { LiveTicket } from "@routewise/shared";
import { type NextRequest, NextResponse } from "next/server";

import { ApiFailure, api } from "@/lib/api";
import { ACCESS_COOKIE, CSRF_COOKIE } from "@/lib/auth/cookies";
import { errorJson } from "@/lib/auth/responses";
import { csrfProblem } from "@/lib/auth/security";
import { liveUrl } from "@/lib/live-url";

export async function POST(request: NextRequest) {
  if (csrfProblem(request, request.cookies.get(CSRF_COOKIE)?.value)) {
    return errorJson(403, "csrf_failed", "Your session expired. Refresh the page and try again.");
  }
  const token = request.cookies.get(ACCESS_COOKIE)?.value;
  if (!token) return errorJson(401, "session_expired", "Sign in again.");
  try {
    const t = await api<LiveTicket>("/v1/live/tickets", { method: "POST", token });
    const res = NextResponse.json({ ...t, url: liveUrl() });
    res.headers.set("cache-control", "no-store");
    return res;
  } catch (e) {
    if (e instanceof ApiFailure && e.status < 500) return errorJson(e.status, e.code, e.message);
    return errorJson(503, "api_unavailable", "Live updates are unavailable right now.");
  }
}
