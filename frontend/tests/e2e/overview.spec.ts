import { expect, test } from "@playwright/test";
import { caseIds, newSession, rawCommand, resetStub, signIn } from "./helpers";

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

  // Breakdown charts read the same overview payload; each has a table view.
  const sev = page.getByTestId("chart-severity");
  await sev.getByRole("button", { name: "Table" }).click();
  await expect(sev.locator("table tbody tr")).toHaveCount(4);
  await expect(page.getByTestId("chart-causes")).toContainText("Configuration");
  // The service most at risk leads the budget list.
  await expect(page.getByTestId("chart-budget").locator("li").first()).toHaveAttribute("data-status", /warning|serious|critical/);

  // The long-form charts and tables are folded until asked for.
  const details = page.getByTestId("overview-details");
  await expect(details).not.toHaveAttribute("open", "");
  await expect(page.getByTestId("chart-error-rate")).toBeHidden();
  await details.locator("summary").click();

  const err = page.getByTestId("chart-error-rate");
  await expect(err).toContainText("Simulated data");
  // Hover shows a crosshair tooltip with the bucket time.
  const svg = err.locator("svg[role=img]");
  await svg.scrollIntoViewIfNeeded();
  const box = (await svg.boundingBox())!;
  await page.mouse.move(box.x + box.width * 0.7, box.y + box.height / 2);
  await expect(page.getByTestId("chart-tooltip")).toContainText("UTC+6");
  // Table view exposes every value without hover.
  await err.getByRole("button", { name: "Table" }).click();
  await expect(err.locator("table tbody tr")).toHaveCount(96);
  await expect(err.locator("table")).toContainText("no data");

  await page.getByTestId("range-1h").click();
  await expect(page).toHaveURL(/range=1h/);
  // A filtered link keeps the details open.
  await expect(page.getByTestId("chart-error-rate")).toBeVisible();
  await page.getByTestId("service-filter").selectOption("payments-api");
  await expect(page).toHaveURL(/service=payments-api/);
  await expect(page.getByTestId("slo-table").locator("tbody tr")).toHaveCount(1);

  await page.getByTestId("decision-queue").getByRole("link").filter({ hasText: "INC-" }).first().click();
  await expect(page.getByTestId("incident-workspace")).toBeVisible();
});

test("theme toggle persists dark mode across reloads", async ({ page }) => {
  await signIn(page, "sre");
  await page.goto("/overview");
  // Appearance lives in the user menu.
  await page.getByTestId("user-menu").click();
  await page.getByTestId("theme-dark").click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await page.getByTestId("user-menu").click();
  await page.getByTestId("theme-system").click();
  await expect(page.locator("html")).not.toHaveAttribute("data-theme", /.+/);
});

test("pipeline: counts come from the lifecycle, move on a real change, and link to the matching incidents", async ({ browser, request }) => {
  const C = await caseIds(request);
  const viewer = await newSession(browser, "sre");
  const v = viewer.page;
  await v.goto("/overview");
  const human = v.getByTestId("pipeline-human");
  const escalated = v.getByTestId("pipeline-escalated");
  const count = (l: typeof human) => l.getByTestId("stage-count");
  const before = { human: Number(await count(human).innerText()), escalated: Number(await count(escalated).innerText()) };
  // First paint never flashes.
  await expect(v.getByTestId("stage-flash")).toHaveCount(0);

  // Someone else escalates an incident that is waiting on a human.
  const actor = await newSession(browser, "sre");
  const r = await rawCommand(actor.page, `/incidents/${C.A}/approvals`, { decision: "escalate", rationale: "pipeline test" }, "pipeline-escalate-01");
  expect(r.status).toBeLessThan(300);

  // The overview refreshes itself; both stages count to their new value and flash once.
  await expect(count(escalated)).toHaveText(String(before.escalated + 1), { timeout: 25_000 });
  await expect(count(human)).toHaveText(String(before.human - 1));
  await expect(escalated.getByTestId("stage-flash")).toHaveCount(1);

  // A stage links to exactly the incidents it counts.
  await escalated.click();
  await expect(v).toHaveURL(/\/incidents\?stage=escalated/);
  await expect(v.getByTestId("stage-filter")).toContainText("Escalated");
  await expect(v.getByTestId("incident-queue").locator(":scope > li")).toHaveCount(before.escalated + 1);
  await viewer.ctx.close();
  await actor.ctx.close();
});

test("workflow steps advance with a motion cue only after a real lifecycle change", async ({ page, request }) => {
  const C = await caseIds(request);
  await signIn(page, "sre");
  await page.goto(`/incidents/${C.A}`);
  const steps = page.getByTestId("workflow-steps");
  await expect(steps.locator('li[aria-current="step"]')).toContainText("Confirm cause");
  await expect(page.getByTestId("workflow-moved")).toHaveText("");

  await page.getByTestId("confirm-attribution").locator("button").click();
  await page.getByLabel("Rationale (recorded with your name)").fill("UO at source with no destination span.");
  await page.getByTestId("confirm-attribution-submit").click();
  await expect(steps.locator('li[aria-current="step"]')).toContainText("Approve fix");
  await expect(page.getByTestId("workflow-moved")).toHaveText("Moved to: Approve fix");
});
