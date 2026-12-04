import { expect, test } from "@playwright/test";
import { newSession, resetStub, signIn } from "./helpers";

test.beforeEach(async ({ request }) => {
  await resetStub(request);
});

test("services: directory from the repo fixtures with the edge path", async ({ page }) => {
  await signIn(page, "sre");
  await page.goto("/services");
  await expect(page.getByTestId("service-table").locator("tbody tr")).toHaveCount(8);
  await expect(page.getByTestId("edge-path")).toContainText("gateway-edge");
  await expect(page.getByTestId("service-table").locator('tr[data-service="fx-rates-cache"]')).toContainText("Off path");
});

test("SLO: canary excluded and counted (B); objective change recomputes from stored data (A)", async ({ browser }) => {
  const plat = await newSession(browser, "platform");
  const p = plat.page;
  await p.goto("/slo?source=model&scenario=B");
  await expect(p.getByTestId("removed-canary-route")).toHaveText("4,242");
  await expect(p.getByTestId("slo-indicator")).toContainText("99.93%");
  await p.goto("/slo?source=model&scenario=A");
  await expect(p.getByTestId("slo-burn")).toHaveText("142×");
  await p.getByTestId("slo-objective-select").selectOption("0.99");
  await p.getByLabel("Rationale (recorded with your name)").fill("Judge asks for 99%.");
  await p.getByTestId("slo-save").click();
  await expect(p.getByTestId("slo-result")).toContainText("objective 0.999 → 0.99");
  await expect(p.getByTestId("slo-objective")).toHaveText("99%");
  await expect(p.getByTestId("slo-burn")).toHaveText("14.2×");
  await p.goto("/audit?entity=SLO");
  await expect(p.getByTestId("entity-history")).toContainText("slo.config.changed");
  await plat.ctx.close();
});

test("SLO backend engine: Django contract, what-if objective and as-of re-evaluate stored telemetry", async ({ page }) => {
  await signIn(page, "sre");
  await page.goto("/slo");
  await expect(page.getByTestId("source-backend")).toHaveAttribute("aria-current", "page");
  await expect(page.getByTestId("backend-indicator")).toContainText("14.2%");
  await expect(page.getByTestId("backend-burn")).toHaveText("142×");
  await expect(page.getByTestId("backend-firing")).toHaveText("4 of 4");
  await expect(page.getByTestId("backend-decision")).toContainText("Page · tier 1");
  await expect(page.getByTestId("backend-decision")).toHaveAttribute("data-route", "page");
  await expect(page.getByTestId("backend-ladder").locator('tr[data-tier="2"]')).toContainText("ticket");

  const perService = page.getByTestId("service-slos");
  await expect(perService.locator('tr[data-service="payments-api"]')).toHaveAttribute("data-basis", "edge_requests");
  await expect(perService.locator('tr[data-service="ledger-service"]')).toHaveAttribute("data-basis", "no_edge_observations");
  await expect(perService.locator('tr[data-service="fx-rates-cache"]')).toHaveAttribute("data-basis", "internal_metrics_only");
  await expect(perService.locator('tr[data-service="ledger-service"]')).toContainText("MET-A3");

  await page.getByTestId("backend-dataset").selectOption("corrected/scenario-B");
  await page.getByTestId("backend-apply").click();
  await expect(page).toHaveURL(/dataset=corrected%2Fscenario-B/);
  await expect(page.getByTestId("backend-removed-canary-route")).toContainText("4,242");
  await expect(page.getByTestId("backend-decision")).toContainText("No tier firing");

  await page.goto("/slo?dataset=corrected/scenario-C");
  await expect(page.getByTestId("backend-decision")).toHaveAttribute("data-route", "ticket");
  await expect(page.getByTestId("backend-decision")).toContainText("nobody is paged");

  await page.goto("/slo?dataset=corrected/scenario-A&objective=0.99");
  await expect(page.getByTestId("backend-objective-text")).toHaveText("99%");
  await expect(page.getByTestId("backend-burn")).toHaveText("14.2×");

  await page.goto("/slo?dataset=corrected/scenario-A&objective=1.5");
  await expect(page.getByText("objective must be above 0")).toBeVisible();
  await page.goto("/slo?dataset=corrected/scenario-Z");
  await expect(page.getByText("no dataset corrected/scenario-Z")).toBeVisible();
});

test("SLO: only a platform engineer can change configuration", async ({ page }) => {
  await signIn(page, "sre");
  await page.goto("/slo?source=model");
  await expect(page.getByTestId("slo-config")).toContainText("Only a platform engineer");
  await expect(page.getByTestId("slo-save")).toBeDisabled();
});

test("observations: logs, traces and metrics carry the evidence IDs attributions cite", async ({ page }) => {
  await signIn(page, "sre");
  await page.goto("/observations?scenario=A&tab=logs");
  await expect(page.getByTestId("obs-logs")).toContainText("LOG-A1");
  await expect(page.getByTestId("obs-logs")).toContainText("UO");
  await page.getByTestId("obs-tab-traces").click();
  await expect(page.getByTestId("obs-traces")).toContainText("SPN-A3");
  await page.getByTestId("obs-tab-metrics").click();
  await expect(page.getByTestId("obs-metrics")).toContainText("envoy_cluster_upstream_rq_pending_overflow");
});

test("revisions: the commit that changed the pool, filterable by object", async ({ page }) => {
  await signIn(page, "sre");
  await page.goto("/revisions");
  await expect(page.getByTestId("revision-table")).toContainText("a41f9c2");
  await page.getByTestId("rev-object").fill("fx-rates-cache");
  await page.getByRole("button", { name: "Filter" }).click();
  await expect(page).toHaveURL(/object=fx-rates-cache/);
  await expect(page.getByTestId("revision-table")).not.toContainText("a41f9c2");
});

test("audit: entity history for an incident", async ({ page }) => {
  await signIn(page, "sre");
  await page.goto("/audit");
  await page.getByTestId("audit-entity").fill("INC-2042");
  await page.getByRole("button", { name: "Look up" }).click();
  await expect(page.getByTestId("entity-history")).toContainText("incident.detected");
});

test("agent: fault replay rejects every faulty output at the expected layer; platform changes autonomy", async ({ browser }) => {
  const plat = await newSession(browser, "platform");
  const p = plat.page;
  await p.goto("/agent");
  await p.getByTestId("run-fault-replay").click();
  const rows = p.getByTestId("fault-replay").locator("tbody tr");
  await expect(rows).toHaveCount(9);
  await expect(p.getByTestId("fault-replay")).toContainText("9 of 9 outputs handled by the expected guardrail");
  await expect(p.getByTestId("fault-replay").locator('tr[data-output="LLM-F3"]')).toContainText("tool");
  await p.getByTestId("level-roll_back-L3").click();
  await p.getByLabel("Rationale (recorded with your name)").fill("Drill: guarded autonomy for rollback.");
  await p.getByTestId("agent-save").click();
  await expect(p.getByTestId("agent-result")).toContainText("roll_back L2 → L3");
  await plat.ctx.close();
});
