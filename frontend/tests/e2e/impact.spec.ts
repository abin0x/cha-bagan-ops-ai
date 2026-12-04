import { expect, test } from "@playwright/test";
import { caseIds, measureRow, resetStub, signIn } from "./helpers";

let C: Record<string, string> = {};

test.beforeEach(async ({ request, page }) => {
  await resetStub(request);
  C = await caseIds(request);
  await signIn(page, "sre");
});

test("Corrected B: raw, stable and canary counts stay distinct", async ({ page }) => {
  await page.goto(`/incidents/${C.B}`);
  await expect(page.getByTestId("impact-summary")).toContainText("18 of 25,758 stable payment requests failed");
  await expect(measureRow(page, "raw")).toContainText("4,260");
  await expect(measureRow(page, "raw")).toContainText("30,000");
  await expect(measureRow(page, "raw")).toContainText("14.2%");
  await expect(measureRow(page, "stable")).toContainText("18");
  await expect(measureRow(page, "stable")).toContainText("25,758");
  await expect(measureRow(page, "stable")).toContainText("0.0699%");
  await expect(measureRow(page, "canary")).toContainText("4,242");
  await expect(measureRow(page, "canary")).toContainText("100%");
  await expect(page.getByTestId("burn-tiers").locator('tr[data-tier="1"]')).toContainText("0.699×");
  await expect(page.getByTestId("exclusions")).toContainText("canary-cohort");
});

test("A: 142× short burn, 11.83× hourly with declared history, unknown without, 99% preview", async ({ page }) => {
  await page.goto(`/incidents/${C.A}`);
  const t1 = page.getByTestId("burn-tiers").locator('tr[data-tier="1"]');
  await expect(t1).toContainText("142×");
  await expect(t1).toContainText("11.83×");
  await expect(t1).toContainText("Short window only — not firing");
  const preview = page.getByTestId("objective-preview");
  await expect(preview.locator("tbody tr").nth(0)).toContainText("11.83×");
  await expect(preview.locator("tbody tr").nth(1)).toContainText("unknown");
  await expect(preview.locator("tbody tr").nth(2)).toContainText("14.2×");
  // counts unchanged by the preview
  await expect(measureRow(page, "eligible")).toContainText("4,260");
  await expect(page.getByTestId("headline")).toContainText("4,260 of 30,000");
  // SEV-1 while still unattributed by a human
  await expect(page.getByTestId("incident-header").getByTestId("severity")).toHaveText(/SEV-1/);
  await expect(page.getByTestId("incident-header").getByTestId("attribution")).toHaveText("Attribution proposed");
});

test("C, D and E counts", async ({ page }) => {
  await page.goto(`/incidents/${C.C}`);
  await expect(measureRow(page, "shed")).toContainText("9,000");
  await expect(measureRow(page, "app")).toContainText("21,000");
  await page.goto(`/incidents/${C.D}`);
  const lva = page.getByTestId("logical-vs-attempts");
  await expect(lva).toContainText("1,200 of 30,000");
  await expect(lva).toContainText("4%");
  await expect(lva).toContainText("3,600 of 32,400");
  await expect(lva).toContainText("11.11%");
  await expect(lva).toContainText("1.08×");
  await expect(lva).toContainText("3 attempts per failed payment");
  await page.goto(`/incidents/${C.E}`);
  await expect(page.getByTestId("incident-header").getByTestId("severity")).toHaveText(/SEV-2/);
  await expect(page.getByTestId("scoped-replicas")).toContainText("CrashLoopBackOff");
  await expect(page.getByTestId("budget")).toContainText("0%");
});

test("N and O keep source scope", async ({ page }) => {
  await page.goto(`/incidents/${C.N}`);
  await expect(page.getByTestId("scoped-routes").locator("tr", { hasText: "Impacted" })).toHaveCount(2);
  await page.goto(`/incidents/${C.O}`);
  // One alert per alerting service; the count comes from the service directory, never a fixed number.
  const alertRows = page.getByTestId("alert-links").locator("tbody tr");
  await expect(alertRows.first()).toBeVisible();
  expect(await alertRows.count()).toBeGreaterThan(1);
});
