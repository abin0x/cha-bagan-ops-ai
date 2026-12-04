import { expect, test } from "@playwright/test";
import { resetStub, signIn } from "./helpers";

test.beforeEach(async ({ request }) => {
  await resetStub(request);
});

test("overview: KPIs, labelled simulated charts, table view and URL filters", async ({ page }) => {
  await signIn(page, "sre");
  await page.goto("/");
  await expect(page).toHaveURL(/\/overview/);
  await expect(page.getByTestId("kpi-success")).toBeVisible();
  await expect(page.getByTestId("kpi-open")).toContainText("18");
  await expect(page.getByTestId("kpi-mttr")).toContainText("n = 1");

  const err = page.getByTestId("chart-error-rate");
  await expect(err).toContainText("Simulated data");
  // Hover shows a crosshair tooltip with the bucket time.
  const svg = err.locator("svg[role=img]");
  const box = (await svg.boundingBox())!;
  await page.mouse.move(box.x + box.width * 0.7, box.y + box.height / 2);
  await expect(page.getByTestId("chart-tooltip")).toContainText("UTC+6");
  // Table view exposes every value without hover.
  await err.getByRole("button", { name: "Table" }).click();
  await expect(err.locator("table tbody tr")).toHaveCount(96);
  await expect(err.locator("table")).toContainText("no data");

  await page.getByTestId("range-1h").click();
  await expect(page).toHaveURL(/range=1h/);
  await page.getByTestId("service-filter").selectOption("payments-api");
  await expect(page).toHaveURL(/service=payments-api/);
  await expect(page.getByTestId("slo-table").locator("tbody tr")).toHaveCount(1);

  await page.getByTestId("decision-queue").getByRole("link").filter({ hasText: "INC-" }).first().click();
  await expect(page.getByTestId("incident-workspace")).toBeVisible();
});

test("theme toggle persists dark mode across reloads", async ({ page }) => {
  await signIn(page, "sre");
  await page.goto("/overview");
  await page.getByTestId("theme-dark").click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await page.getByTestId("theme-system").click();
  await expect(page.locator("html")).not.toHaveAttribute("data-theme", /.+/);
});
