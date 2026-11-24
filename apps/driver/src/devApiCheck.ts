/**
 * Dev only: is the API running older code than this app? A dev API left running across a merge
 * kept serving old answers three times during #16 and #60 phone tests (codes not sent, a stuck
 * update, cash missing from the summary). The app knows its own commit (app.config.ts) and asks
 * /health for the API's; `DevApiBanner` shows a warning when the API's commit is older.
 */
import Constants from "expo-constants";
import type { HealthResponse } from "@routewise/shared";

export type Build = { commit: string | null; commitTime: string | null };

/** This bundle's commit, from app.config.ts (null outside a git checkout). */
export function appBuild(): Build {
  const extra = (Constants.expoConfig?.extra ?? {}) as { gitCommit?: string | null; gitCommitTime?: string | null };
  return { commit: extra.gitCommit ?? null, commitTime: extra.gitCommitTime ?? null };
}

const sha = (c: string | null | undefined) => (c ?? "").replace(/-dirty$/, "");

/** True only when both commits and times are known, they differ, and the API's is older. */
export function apiIsBehind(app: Build, api: Pick<HealthResponse, "commit" | "commitTime">): boolean {
  const a = sha(app.commit);
  const b = sha(api.commit);
  if (!a || !b || b === "unknown" || a === b) return false;
  const appAt = Date.parse(app.commitTime ?? "");
  const apiAt = Date.parse(api.commitTime ?? "");
  if (Number.isNaN(appAt) || Number.isNaN(apiAt)) return false;
  return apiAt < appAt;
}
