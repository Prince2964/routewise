// GET /api/orders/template?format=csv|xlsx: the orders template, from the API with the
// session's token (a plain link can't carry it).
import { type NextRequest, NextResponse } from "next/server";

import { apiUrl } from "@/lib/api";
import { ACCESS_COOKIE } from "@/lib/auth/cookies";

export async function GET(request: NextRequest) {
  const format = request.nextUrl.searchParams.get("format") === "csv" ? "csv" : "xlsx";
  const token = request.cookies.get(ACCESS_COOKIE)?.value;
  const back = `/api/auth/refresh?next=${encodeURIComponent("/orders")}`;
  if (!token) return NextResponse.redirect(new URL(back, request.url));
  let res: Response;
  try {
    res = await fetch(`${apiUrl()}/v1/orders/template?format=${format}`, {
      headers: { authorization: `Bearer ${token}` },
      cache: "no-store",
    });
  } catch {
    return new NextResponse("Can't reach RouteWise right now.", { status: 503 });
  }
  if (res.status === 401) return NextResponse.redirect(new URL(back, request.url));
  if (!res.ok) return new NextResponse("Couldn't get the template.", { status: res.status });
  return new NextResponse(res.body, {
    headers: {
      "content-type": res.headers.get("content-type") ?? "application/octet-stream",
      "content-disposition":
        res.headers.get("content-disposition") ?? `attachment; filename="routewise-orders.${format}"`,
    },
  });
}
