// POST /api/imports: forwards an orders file (multipart) to POST /v1/imports with the session's
// token. A route handler, not a server action: actions cap request bodies at 1 MB and files can
// be up to 5 MB.
import { type NextRequest, NextResponse } from "next/server";

import { apiUrl, clientIpOf } from "@/lib/api";
import { ACCESS_COOKIE, CSRF_COOKIE } from "@/lib/auth/cookies";
import { errorJson } from "@/lib/auth/responses";
import { csrfProblem } from "@/lib/auth/security";

const MAX_BYTES = 5 * 1024 * 1024;

export async function POST(request: NextRequest) {
  if (csrfProblem(request, request.cookies.get(CSRF_COOKIE)?.value)) {
    return errorJson(403, "csrf_failed", "Your session expired. Refresh the page and try again.");
  }
  const token = request.cookies.get(ACCESS_COOKIE)?.value;
  if (!token) return errorJson(401, "session_expired", "Your session expired.");

  const form = await request.formData().catch(() => null);
  const file = form?.get("file");
  if (!(file instanceof File)) return errorJson(422, "invalid_file", "Choose a file to upload.");
  if (file.size > MAX_BYTES) {
    return errorJson(422, "invalid_file", "The file is larger than 5 MB: split it into smaller files.");
  }

  const body = new FormData();
  body.set("file", file, file.name);
  const headers: Record<string, string> = { authorization: `Bearer ${token}` };
  const ip = clientIpOf(request);
  if (ip) headers["x-forwarded-for"] = ip;
  let res: Response;
  try {
    res = await fetch(`${apiUrl()}/v1/imports`, { method: "POST", body, headers, cache: "no-store" });
  } catch {
    return errorJson(503, "service_unavailable", "Can't reach RouteWise right now. Try again.");
  }
  if (res.status === 401) return errorJson(401, "session_expired", "Your session expired.");
  return new NextResponse(await res.text(), {
    status: res.status,
    headers: { "content-type": res.headers.get("content-type") ?? "application/json" },
  });
}
