// POST /api/auth/login: email + password -> session cookies. Console roles only.
import type { NextRequest } from "next/server";

import { CSRF_COOKIE } from "@/lib/auth/cookies";
import { errorJson } from "@/lib/auth/responses";
import { csrfProblem } from "@/lib/auth/security";
import { signIn } from "@/lib/auth/sign-in";

export async function POST(request: NextRequest) {
  if (csrfProblem(request, request.cookies.get(CSRF_COOKIE)?.value)) {
    return errorJson(403, "csrf_failed", "Your session expired. Refresh the page and try again.");
  }
  const body = (await request.json().catch(() => null)) as { email?: unknown; password?: unknown };
  if (typeof body?.email !== "string" || typeof body?.password !== "string") {
    return errorJson(422, "validation_error", "Enter your email and password.");
  }
  return signIn(request, body.email, body.password);
}
