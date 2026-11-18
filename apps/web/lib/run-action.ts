// Runs a server action from a form. If the session expired mid-form (the access cookie is
// gone), refreshes it silently and retries once, so what the user typed isn't lost.
import type { ActionResult } from "@/lib/action-result";
import { postJson } from "@/lib/client-api";

export async function runAction<T>(
  action: () => Promise<ActionResult<T>>,
  onSignedOut: () => void = () => {
    const next = window.location.pathname + window.location.search;
    window.location.assign(`/login?next=${encodeURIComponent(next)}`);
  },
): Promise<ActionResult<T>> {
  const first = await action();
  if (first.ok || first.code !== "session_expired") return first;
  const refreshed = await postJson("/api/auth/refresh", {}).catch(() => null);
  if (!refreshed?.ok) {
    onSignedOut();
    return first;
  }
  return action();
}
