// POST /api/auth/demo: "Try the demo" (#119). Signs in as the demo dispatcher with credentials
// only this server knows; 404 where no demo is set up.
import type { NextRequest } from "next/server";

import { CSRF_COOKIE } from "@/lib/auth/cookies";
import { errorJson } from "@/lib/auth/responses";
import { csrfProblem } from "@/lib/auth/security";
import { signIn } from "@/lib/auth/sign-in";
import { demoAccount } from "@/lib/demo";

export async function POST(request: NextRequest) {
  if (csrfProblem(request, request.cookies.get(CSRF_COOKIE)?.value)) {
    return errorJson(403, "csrf_failed", "Your session expired. Refresh the page and try again.");
  }
  const demo = demoAccount();
  if (!demo) return errorJson(404, "not_found", "There's no demo on this server.");
  return signIn(request, demo.email, demo.password);
}
