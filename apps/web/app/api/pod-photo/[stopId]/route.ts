// GET /api/pod-photo/{stopId}: a stop's delivery photo (#16). The API gives a link that works
// for 5 minutes (only when asked, so links in the planner never go stale); we send the browser
// there. A plain link can't carry the session's token, so it goes through here.
import { type NextRequest, NextResponse } from "next/server";
import type { PodPhotoLink } from "@routewise/shared";

import { ApiFailure, api } from "@/lib/api";
import { ACCESS_COOKIE } from "@/lib/auth/cookies";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export async function GET(request: NextRequest, ctx: { params: Promise<{ stopId: string }> }) {
  const { stopId } = await ctx.params;
  if (!UUID.test(stopId)) return new NextResponse("No such photo.", { status: 404 });
  const token = request.cookies.get(ACCESS_COOKIE)?.value;
  const back = `/api/auth/refresh?next=${encodeURIComponent("/route-planner")}`;
  if (!token) return NextResponse.redirect(new URL(back, request.url));
  try {
    const link = await api<PodPhotoLink>(`/v1/stops/${stopId}/photo`, { token });
    const res = NextResponse.redirect(link.url, 302);
    res.headers.set("cache-control", "no-store");
    return res;
  } catch (e) {
    if (e instanceof ApiFailure && e.status === 401) return NextResponse.redirect(new URL(back, request.url));
    if (e instanceof ApiFailure && e.status === 404) return new NextResponse("No photo for this stop.", { status: 404 });
    return new NextResponse("Can't get the photo right now.", { status: 503 });
  }
}
