import { defineConfig, devices } from "@playwright/test";

export default defineConfig({
  testDir: "./tests",
  fullyParallel: false,
  workers: 1,
  timeout: 30_000,
  reporter: [["list"], ["html", { open: "never" }]],
  globalSetup: "./tests/start-acceptance.ts",
  use: {
    ...devices["Desktop Chrome"],
    ...(process.platform === "win32" ? { channel: "chrome" } : {}),
    baseURL: "http://127.0.0.1:8910",
    trace: "retain-on-failure",
  },
});
