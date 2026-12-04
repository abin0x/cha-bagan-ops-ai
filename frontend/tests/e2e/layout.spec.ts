import { expect, test } from "@playwright/test";
import { caseIds, resetStub, signIn } from "./helpers";

let C: Record<string, string> = {};

test.beforeEach(async ({ request }) => {
  await resetStub(request);
  C = await caseIds(request);
});

test("390 px: summary, impact, then decision before investigation details", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await signIn(page, "sre");
  await page.goto(`/incidents/${C.F}`);
  for (const id of ["impact-panel", "decision-panel", "findings-panel"]) await expect(page.getByTestId(id)).toBeVisible();
  const impact = await page.getByTestId("impact-panel").boundingBox();
  const decision = await page.getByTestId("decision-panel").boundingBox();
  const findings = await page.getByTestId("findings-panel").boundingBox();
  expect(impact!.y).toBeLessThan(decision!.y);
  expect(decision!.y).toBeLessThan(findings!.y);
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(overflow).toBeLessThanOrEqual(1);
});

test("keyboard: queue rows navigable with arrows; skip link present", async ({ page }) => {
  await signIn(page, "sre");
  const first = page.locator("a[data-row-link]").first();
  await first.focus();
  await page.keyboard.press("ArrowDown");
  await expect(page.locator("a[data-row-link]").nth(1)).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("incident-workspace")).toBeVisible();
  await expect(page.locator(".skip-link")).toHaveAttribute("href", "#main");
});

test("queue filters are shareable URLs and distinguish no-match from empty", async ({ page }) => {
  await signIn(page, "sre");
  await page.getByRole("button", { name: "Held" }).click();
  await expect(page).toHaveURL(/status=held/);
  await page.reload();
  await expect(page.getByRole("button", { name: "Held" })).toHaveAttribute("aria-pressed", "true");
  await page.goto("/incidents?q=zzznothing");
  await expect(page.getByTestId("queue-nomatch")).toBeVisible();
});

test("platform health shows undeployed dependencies as unknown, not healthy", async ({ page }) => {
  await signIn(page, "sre");
  await page.goto("/platform-health");
  await expect(page.getByTestId("health-components").locator('tr[data-component="collector"]')).toHaveAttribute("data-status", "unknown");
  await expect(page.getByTestId("platform-alert")).toHaveCount(3);
  // Backend probe: the health contract of backend/entrypoints/api/health.py
  const backend = page.getByTestId("backend-health");
  await expect(backend.getByTestId("backend-ready")).toHaveText("Ready");
  await expect(backend.getByTestId("backend-instances")).toHaveText("1");
  await expect(backend).toContainText("GET /status");
  await expect(backend).toContainText("metrics_query");
});
