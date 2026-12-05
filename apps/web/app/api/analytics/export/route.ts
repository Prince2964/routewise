// GET /api/analytics/export?start=&end=[&depot=&driver=&vehicle=][&by=driver] (#19): the
// Analytics page's numbers as CSV, one row per day (or per driver), from the API with the
// session's token (a plain download link can't carry it).
import type { Analytics } from "@routewise/shared";
import { type NextRequest, NextResponse } from "next/server";

import { apiUrl } from "@/lib/api";
import { apiQuery, dailyCsv, driversCsv } from "@/lib/analytics";
import { ACCESS_COOKIE } from "@/lib/auth/cookies";

export async function GET(request: NextRequest) {
  const sp = request.nextUrl.searchParams;
  const token = request.cookies.get(ACCESS_COOKIE)?.value;
  const back = `/api/auth/refresh?next=${encodeURIComponent("/analytics")}`;
  if (!token) return NextResponse.redirect(new URL(back, request.url));
  const q = {
    start: sp.get("start") ?? "",
    end: sp.get("end") ?? "",
    depot: sp.get("depot"),
    driver: sp.get("driver"),
    vehicle: sp.get("vehicle"),
  };
  let res: Response;
  try {
    res = await fetch(`${apiUrl()}/v1/analytics${apiQuery(q)}`, {
      headers: { accept: "application/json", authorization: `Bearer ${token}` },
      cache: "no-store",
    });
  } catch {
    return new NextResponse("Can't reach RouteWise right now.", {
      status: 503,
    });
  }
  if (res.status === 401) return NextResponse.redirect(new URL(back, request.url));
  if (!res.ok)
    return new NextResponse("Couldn't export the analytics.", {
      status: res.status,
    });
  const data = (await res.json()) as Analytics;
  const byDriver = sp.get("by") === "driver";
  const name = `routewise-${byDriver ? "drivers" : "daily"}-${data.start}-to-${data.end}.csv`;
  return new NextResponse(byDriver ? driversCsv(data) : dailyCsv(data), {
    headers: {
      "content-type": "text/csv; charset=utf-8",
      "content-disposition": `attachment; filename="${name}"`,
      "cache-control": "private, no-store",
    },
  });
}
