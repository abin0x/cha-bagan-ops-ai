import { expect, test } from "@playwright/test";

test("B preserves the raw, eligible, and failed canary cohorts", async ({ page }) => {
  const external: string[] = [];
  await page.route("**/*", async (route) => {
    if (new URL(route.request().url()).hostname === "127.0.0.1") return route.continue();
    external.push(route.request().url());
    await route.abort();
  });
  await page.goto("/incidents?mode=fixture&scope=%2Fv1%2Fpayments%2Fauthorize");
  await expect(page.getByRole("heading", { name: "Incident queue" })).toBeVisible();
  const stylesheet = await page.locator('link[rel="stylesheet"][href^="/_next/"]').first().getAttribute("href");
  const asset = await page.request.get(stylesheet!);
  expect(asset.ok()).toBeTruthy();
  expect(asset.headers()["cache-control"]).toContain("immutable");
  expect((await page.request.get("/api/readyz")).ok()).toBeTruthy();
  await expect(page.getByLabel("Incident scope")).toHaveValue("/v1/payments/authorize");
  await page.getByRole("link", { name: "B", exact: true }).focus();
  await page.keyboard.press("Enter");
  const raw = page.getByRole("row", { name: /Raw edge failures/ }).first();
  const stable = page.getByRole("row", { name: /Stable eligible failures/ }).first();
  await expect(raw).toContainText("4,260");
  await expect(raw).toContainText("30,000");
  await expect(raw).toContainText("14.2%");
  await expect(stable).toContainText("18");
  await expect(stable).toContainText("25,758");
  await expect(stable).toContainText("0.0699%");
  await expect(page.getByRole("row", { name: /Failed canary traffic/ }).first()).toContainText("4,242");
  expect(external).toEqual([]);
});

test("A evidence deep links survive reload and the objective preview preserves counts", async ({ page }) => {
  const response = await page.goto("/incidents/A?mode=fixture&evidence=a-diff");
  expect(response?.headers()["cache-control"]).toContain("no-store");
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("heading", { name: "Stored configuration diff" })).toBeVisible();
  await page.reload();
  await expect(dialog).toContainText("git show 4fdc8ea");
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  await expect(page).toHaveURL(/mode=fixture$/);
  await page.getByText("Burn tiers and error budget", { exact: true }).click();
  const firstTier = page.getByRole("row", { name: /14\.4×/ }).first();
  await expect(firstTier).toContainText("142×");
  await expect(firstTier).toContainText("11.83×");
  await page.getByLabel("Read-only objective preview").selectOption("99");
  await expect(firstTier).toContainText("14.2×");
  await expect(page.getByRole("row", { name: /Raw edge failures/ }).first()).toContainText("4,260");
});

test("healthy and M share an applied revision but diverge on payment recovery", async ({ page }) => {
  const posts: string[] = [];
  page.on("request", (request) => { if (request.method() !== "GET" && request.url().includes("/api/")) posts.push(request.url()); });
  await page.goto("/replays/compare?mode=fixture&left=healthy&right=m");
  await expect(page.getByRole("heading", { name: "Recovery comparison" })).toBeVisible();
  await expect(page.getByText("7b3c41a", { exact: true })).toHaveCount(2);
  await expect(page.getByText("5 of 5 healthy minutes")).toBeVisible();
  await expect(page.getByText("0 of 5 healthy minutes")).toBeVisible();
  await expect(page.getByText("Eligible", { exact: true })).toBeVisible();
  await expect(page.getByText("Incident open", { exact: false })).toBeVisible();
  await expect(page.getByText(/Scoped retry load shedding held/i)).toBeVisible();
  await expect(page.getByRole("heading", { name: "Aligned payment samples" })).toBeVisible();
  await page.getByRole("link", { name: "Sync evidence" }).last().click();
  await expect(page.getByRole("dialog")).toContainText("7b3c41a");
  await page.reload();
  await expect(page.getByRole("dialog")).toBeVisible();
  await page.goBack();
  await expect(page.getByRole("dialog")).toBeHidden();
  await page.getByRole("link", { name: "Open run" }).last().click();
  await page.getByRole("link", { name: "Previous event" }).click();
  await expect(page.getByRole("heading", { name: "Recorded playback" })).toBeVisible();
  expect(posts).toEqual([]);
});

test("blocked official inputs and unsafe source text remain inspectable", async ({ page }) => {
  await page.goto("/replays/official-b?mode=fixture");
  await expect(page.getByRole("heading", { name: "Replay input required" })).toBeVisible();
  await expect(page.getByText(/official corrected source fixture for case B/i)).toBeVisible();
  await page.goto("/replays/compare?mode=fixture&left=healthy&right=official-m");
  await expect(page.getByRole("heading", { name: "Alignment unavailable" })).toBeVisible();
  await page.goto("/incidents/Q?mode=fixture&evidence=q-untrusted-pr");
  await expect(page.getByRole("dialog")).toContainText('<review-note authority="unverified">');
  await expect(page.getByRole("dialog").locator("review-note")).toHaveCount(0);
  await page.keyboard.press("Escape");
  await expect(page.getByRole("heading", { name: "Diagnosis and evidence" })).toBeVisible();
});

test("390px workspace keeps impact and the held decision readable", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/incidents/M?mode=fixture");
  await expect(page.getByRole("heading", { name: "Customer impact" })).toBeVisible();
  await expect(page.getByRole("heading", { name: /current decision/i })).toBeVisible();
  const decision = await page.getByRole("heading", { name: /current decision/i }).boundingBox();
  const investigation = await page.getByRole("heading", { name: "Diagnosis and evidence" }).boundingBox();
  expect(decision!.y).toBeLessThan(investigation!.y);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
  await page.screenshot({ path: test.info().outputPath("mobile-incident.png"), fullPage: true });
});
