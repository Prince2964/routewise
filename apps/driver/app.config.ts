/**
 * app.json plus the git commit this bundle was started from (and its time), read when Metro
 * starts. In dev the app compares them with the API's /health and warns when the API runs older
 * code (src/devApiCheck.ts). Never fails the build: no git means no warning.
 */
import { execSync } from "node:child_process";
import type { ConfigContext, ExpoConfig } from "expo/config";

function git(args: string): string | null {
  try {
    return execSync(`git ${args}`, { cwd: __dirname, stdio: ["ignore", "pipe", "ignore"] }).toString().trim() || null;
  } catch {
    return null;
  }
}

export default ({ config }: ConfigContext): ExpoConfig =>
  ({
    ...config,
    extra: {
      ...config.extra,
      gitCommit: git("rev-parse --short=7 HEAD"),
      gitCommitTime: git("log -1 --format=%cI"),
    },
  }) as ExpoConfig;
