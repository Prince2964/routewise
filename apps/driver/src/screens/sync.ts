import type { TFunction } from "i18next";
import type { DriverRoute } from "@routewise/shared";

import type { OutboxAction } from "../outbox/outbox";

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

/** Why an update couldn't be sent, in the driver's language. */
export function attentionText(t: TFunction, a: OutboxAction, route: DriverRoute | null): string {
  const code = a.error ?? "unknown";
  const why = KNOWN.has(code)
    ? t(`sync.why.${code}`, { status: a.serverStatus ? t(`status_lower.${a.serverStatus}`) : "" })
    : t("sync.why.unknown", { code });
  if (a.kind === "start_route") return t("sync.attentionRoute", { why });
  const n = route?.stops.find((s) => s.id === a.stopId)?.sequence ?? "?";
  return t("sync.attentionStop", { n, why });
}
