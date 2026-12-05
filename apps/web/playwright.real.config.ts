// One end-to-end test against the real API (the Docker image + Postgres in CI, or a local
// `python -m app`). Needs E2E_EMAIL / E2E_PASSWORD / E2E_ORG_NAME for a seeded org admin.
// Run `pnpm build` first.
import { defineConfig, devices } from "@playwright/test";

const WEB_PORT = 3200;

export default defineConfig({
  testDir: "./e2e/real",
  // One file at a time: the tests share one org, and orders.spec and plans.spec import the same
  // sample file (plans.spec moves the undated orders to its own date). In parallel they raced.
  workers: 1,
  forbidOnly: !!process.env.CI,
  reporter: "list",
  use: {
    ...devices["Desktop Chrome"],
    viewport: { width: 1366, height: 768 },
    baseURL: `http://localhost:${WEB_PORT}`,
    trace: "retain-on-failure",
  },
  webServer: {
    command: `pnpm exec next start --port ${WEB_PORT}`,
    url: `http://localhost:${WEB_PORT}/login`,
    env: { API_URL: process.env.API_URL ?? "http://localhost:8000" },
    reuseExistingServer: !process.env.CI,
  },
});
