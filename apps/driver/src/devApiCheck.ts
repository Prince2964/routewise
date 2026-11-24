/**
 * Dev only: is the API running older code than this app? A dev API left running across a merge
 * kept serving old answers three times during #16 and #60 phone tests (codes not sent, a stuck
 * update, cash missing from the summary). The app knows the latest commit in its checkout that
 * changed the API's code (app.config.ts) and asks /health which commit the API runs;
 * `DevApiBanner` warns when the running API is older than that change. An app-only commit after
 * it never warns: the API has nothing new to run.
 */
import Constants from "expo-constants";
import type { HealthResponse } from "@routewise/shared";

export type Build = { commit: string | null; commitTime: string | null };

/** The latest API change in this checkout, from app.config.ts (null outside a git checkout). */
export function appBuild(): Build {
  const extra = (Constants.expoConfig?.extra ?? {}) as { apiChangeCommit?: string | null; apiChangeTime?: string | null };
  return { commit: extra.apiChangeCommit ?? null, commitTime: extra.apiChangeTime ?? null };
}

const sha = (c: string | null | undefined) => (c ?? "").replace(/-dirty$/, "");

/**
 * True only when both commits and times are known, they differ, and the API's is older than the
 * latest API change (`app`).
 */
export function apiIsBehind(app: Build, api: Pick<HealthResponse, "commit" | "commitTime">): boolean {
  const a = sha(app.commit);
  const b = sha(api.commit);
  if (!a || !b || b === "unknown" || a === b) return false;
  const appAt = Date.parse(app.commitTime ?? "");
  const apiAt = Date.parse(api.commitTime ?? "");
  if (Number.isNaN(appAt) || Number.isNaN(apiAt)) return false;
  return apiAt < appAt;
}
