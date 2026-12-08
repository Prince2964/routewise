import type { Driver, OrderList, PlanDetail, PlanSummary } from "@routewise/shared";
import { Route } from "lucide-react";
import type { Metadata } from "next";

import { practicePlanHref } from "@/components/planner/demo-plan-note";
import { RoutePlanner } from "@/components/planner/route-planner";
import { MapPlaceholder } from "@/components/shell/placeholders";
import { ApiFailure } from "@/lib/api";
import { todayIST } from "@/lib/format";
import { apiGet, loadDepots } from "@/lib/session";

import {
  createPlan,
  editPlan,
  getJob,
  optimizePlan,
  publishPlan,
  refreshPlanner,
  setRouteDriver,
  undoEdit,
  unpublishPlan,
} from "./actions";

export const metadata: Metadata = { title: "Route Planner" };

type Params = { date?: string; plan?: string; route?: string; depot?: string };

const UUID = /^[0-9a-f-]{36}$/i;

export default async function Page({ searchParams }: { searchParams: Promise<Params> }) {
  const sp = await searchParams;
  const today = todayIST();
  const date = sp.date && /^\d{4}-\d{2}-\d{2}$/.test(sp.date) ? sp.date : today;
  const depots = await loadDepots();
  // The top-right select picks the depot; "All depots" plans the first one.
  const depot = depots.find((d) => d.id === sp.depot) ?? depots[0] ?? null;
  if (!depot) {
    return (
      <MapPlaceholder
        title="Route Planner"
        icon={Route}
        empty="No depot yet"
        hint="Plans start from a depot. Add one, with vans at it, then come back to optimize the day's orders."
      />
    );
  }

  const [plans, orders, drivers] = await Promise.all([
    apiGet<PlanSummary[]>(`/v1/plans?date=${date}`),
    apiGet<OrderList>(`/v1/orders?${new URLSearchParams({ date, pageSize: "1" })}`),
    // For the route driver picker (#14): active drivers, by name.
    apiGet<Driver[]>("/v1/drivers?active=true").catch(() => [] as Driver[]),
  ]);
  const forDepot = plans.filter((p) => p.depot.id === depot.id);
  // The plan in the URL, else the newest for this depot and date.
  const chosen =
    (sp.plan && UUID.test(sp.plan) ? forDepot.find((p) => p.id === sp.plan) : undefined) ??
    forDepot[0] ??
    null;
  const detail = chosen
    ? await apiGet<PlanDetail>(`/v1/plans/${chosen.id}`).catch((e: unknown) => {
        if (e instanceof ApiFailure && e.status === 404) return null; // deleted meanwhile
        throw e;
      })
    : null;

  // The public demo (#20): a live plan is view only for visitors; its note links to the
  // practice plan (this date's, else today's).
  let practiceHref: string | null = null;
  if (detail?.viewOnly) {
    const onDate = forDepot.find((p) => p.demoKind === "practice");
    const practice =
      onDate ??
      (date === today
        ? undefined
        : (await apiGet<PlanSummary[]>(`/v1/plans?date=${today}`).catch(() => [] as PlanSummary[])).find(
            (p) => p.depot.id === depot.id && p.demoKind === "practice",
          ));
    if (practice) practiceHref = practicePlanHref(practice.date, practice.id, sp.depot);
  }

  return (
    <RoutePlanner
      // A new plan (or date / depot) starts fresh: selection, sort, job progress.
      key={`${date}|${depot.id}|${detail?.id ?? "none"}`}
      date={date}
      today={today}
      depot={{ id: depot.id, name: depot.name, location: depot.location }}
      plan={detail}
      ordersForDate={orders.total}
      practiceHref={practiceHref}
      drivers={drivers
        .map((d) => ({ id: d.id, name: d.name }))
        .sort((a, b) => a.name.localeCompare(b.name))}
      actions={{
        createPlan,
        optimizePlan,
        getJob,
        refreshPlanner,
        editPlan,
        undoEdit,
        publishPlan,
        unpublishPlan,
        setRouteDriver,
      }}
    />
  );
}
