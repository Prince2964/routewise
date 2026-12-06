// End-to-end tests against `next start` and a mock API (e2e/mock-api.mjs).
// Run `pnpm build` first. The real-API test has its own config: playwright.real.config.ts.
import { defineConfig, devices } from "@playwright/test";

const WEB_PORT = 3100;
const API_PORT = 4010;

export default defineConfig({
  testDir: "./e2e/mock",
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: {
    baseURL: `http://localhost:${WEB_PORT}`,
    trace: "retain-on-failure",
  },
  projects: [
    {
      name: "desktop",
      use: { ...devices["Desktop Chrome"], viewport: { width: 1366, height: 768 } },
    },
    {
      name: "tablet",
      use: { ...devices["Desktop Chrome"], viewport: { width: 1024, height: 768 } },
    },
  ],
  webServer: [
    {
      command: "node e2e/mock-api.mjs",
      url: `http://localhost:${API_PORT}/health`,
      env: { MOCK_API_PORT: String(API_PORT) },
      reuseExistingServer: !process.env.CI,
    },
    {
      command: `pnpm exec next start --port ${WEB_PORT}`,
      url: `http://localhost:${WEB_PORT}/login`,
      env: {
        API_URL: `http://localhost:${API_PORT}`,
        // Try the demo (#119) signs in as the mock's dispatcher.
        DEMO_CONSOLE_EMAIL: "dispatch@sharma.test",
        DEMO_CONSOLE_PASSWORD: "correct-horse",
      },
      reuseExistingServer: !process.env.CI,
    },
  ],
});
