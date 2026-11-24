import type { TFunction } from "i18next";
import type { DriverRoute } from "@routewise/shared";

import { isStuck, type OutboxAction } from "../outbox/outbox";

/** Why a stuck update keeps failing (it's retried; these aren't refusals). */
const STUCK = new Set(["internal_error", "storage_unavailable", "upload_failed", "photo_missing", "unknown"]);

const KNOWN = new Set([
  "stop_already_completed",
  "route_not_started",
  "route_withdrawn",
  "route_not_today",
  "not_found",
  "client_action_conflict",
  "validation_error",
  "photo_lost",
  "upload_refused",
]);

/** Why an update couldn't be sent (refused, or stuck), in the driver's language. */
export function attentionText(t: TFunction, a: OutboxAction, route: DriverRoute | null): string {
  const code = a.error ?? "unknown";
  const why = isStuck(a)
    ? STUCK.has(code)
      ? t(`sync.stuckWhy.${code}`)
      : t("sync.stuckWhy.other", { code })
    : KNOWN.has(code)
      ? t(`sync.why.${code}`, { status: a.serverStatus ? t(`status_lower.${a.serverStatus}`) : "" })
      : t("sync.why.unknown", { code });
  // From a route that isn't today's any more (a new day, or dispatch replaced it).
  if (!route || a.routeId !== route.id) return t("sync.earlierRoute", { why });
  if (a.kind === "start_route") return t("sync.attentionRoute", { why });
  if (a.kind === "complete_route") return t("sync.attentionEnd", { why });
  const n = route.stops.find((s) => s.id === a.stopId)?.sequence ?? "?";
  return t("sync.attentionStop", { n, why });
}
