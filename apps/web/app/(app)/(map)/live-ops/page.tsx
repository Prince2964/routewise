import type { PlanDetail, PlanSummary } from "@routewise/shared";
import { Radar } from "lucide-react";
import type { Metadata } from "next";

import { LiveOps } from "@/components/live/live-ops";
import { MapPlaceholder, istNow } from "@/components/shell/placeholders";
import { ApiFailure } from "@/lib/api";
import { todayIST } from "@/lib/format";
import { apiGet, loadDepots } from "@/lib/session";

export const metadata: Metadata = { title: "Live Ops" };
export const dynamic = "force-dynamic";

type Params = { depot?: string };

/**
 * Live Ops (#17): today's published plan for the depot, with each van where its driver last
 * was (live WebSocket, ADR 0003) and each route's progress.
 */
export default async function Page({ searchParams }: { searchParams: Promise<Params> }) {
  const sp = await searchParams;
  const today = todayIST();
  const depots = await loadDepots();
  const depot = depots.find((d) => d.id === sp.depot) ?? depots[0] ?? null;
  if (!depot) {
    return (
      <MapPlaceholder
        title="Live Ops"
        subtitle={istNow()}
        icon={Radar}
        empty="No routes are running yet"
        hint="When drivers start today's published routes, their vans, progress and alerts appear here."
      />
    );
  }

  const plans = await apiGet<PlanSummary[]>(`/v1/plans?date=${today}`);
  const published = plans.find((p) => p.depot.id === depot.id && p.status === "published") ?? null;
  const plan = published
    ? await apiGet<PlanDetail>(`/v1/plans/${published.id}`).catch((e: unknown) => {
        if (e instanceof ApiFailure && e.status === 404) return null; // deleted meanwhile
        throw e;
      })
    : null;

  return (
    <LiveOps
      key={`${depot.id}|${plan?.id ?? "none"}`}
      date={today}
      depot={{ id: depot.id, name: depot.name, location: depot.location }}
      plan={plan}
    />
  );
}
