import { defineConfig, devices } from "@playwright/test";

/**
 * Browser acceptance against the BUILT Next.js server (`npm run build` first)
 * and the team-generated dev API stub. Server-side reads go Node → API, so
 * request interception cannot fake them: the stub is a real HTTP process.
 * Tests share one stub and reset it, so they run serially.
 */
const API_PORT = Number(process.env.CHABAGAN_E2E_API_PORT ?? 8000); // must match CHABAGAN_API_ORIGIN used at build time
const WEB_PORT = Number(process.env.WEB_PORT ?? 3000);
// Judge setup: the console against only what the Django backend serves today (no stub fallback).
// Server-side reads follow CHABAGAN_API_ORIGIN at run time, so the same build serves both.
const BACKEND_ONLY_API_PORT = Number(process.env.CHABAGAN_E2E_BACKEND_ONLY_API_PORT ?? 8001);
const BACKEND_ONLY_WEB_PORT = Number(process.env.BACKEND_ONLY_WEB_PORT ?? 3001);

export default defineConfig({
  testDir: "./tests/e2e",
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 60_000,
  expect: { timeout: 10_000 },
  reporter: [["list"], ["html", { open: "never" }]],
  use: {
    baseURL: `http://localhost:${WEB_PORT}`,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    timezoneId: "UTC",
  },
  projects: [
    { name: "desktop", use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 } } },
  ],
  webServer: [
    {
      command: "node mock-api/server.mjs",
      url: `http://127.0.0.1:${API_PORT}/readyz`,
      env: { DEV_API_PORT: String(API_PORT), DEV_API_ALLOW_RESET: "1", DEV_API_STEP_MS: "250", DEV_API_COMMAND_DELAY_MS: "300", DEV_API_INCIDENT_BASE: String(3000 + Math.floor(Math.random() * 6000)) },
      reuseExistingServer: !process.env.CI,
    },
    {
      command: `npx next start -p ${WEB_PORT}`,
      url: `http://localhost:${WEB_PORT}/api/readyz`,
      env: { NEXT_TELEMETRY_DISABLED: "1" },
      reuseExistingServer: !process.env.CI,
    },
    {
      command: "node mock-api/server.mjs",
      url: `http://127.0.0.1:${BACKEND_ONLY_API_PORT}/readyz`,
      env: { DEV_API_PORT: String(BACKEND_ONLY_API_PORT), DEV_API_BACKEND_ONLY: "1" },
      reuseExistingServer: !process.env.CI,
    },
    {
      command: `npx next start -p ${BACKEND_ONLY_WEB_PORT}`,
      url: `http://localhost:${BACKEND_ONLY_WEB_PORT}/slo`,
      env: { NEXT_TELEMETRY_DISABLED: "1", CHABAGAN_API_ORIGIN: `http://127.0.0.1:${BACKEND_ONLY_API_PORT}` },
      reuseExistingServer: !process.env.CI,
    },
  ],
});
