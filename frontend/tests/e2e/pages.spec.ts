import { expect, test, type APIRequestContext } from "@playwright/test";
import { API, caseIds, newSession, resetStub, signIn } from "./helpers";

test.beforeEach(async ({ request }) => {
  await resetStub(request);
});

/** Expected values are read from the API, never written into the test: a new seed or renamed ids must not break it. */
async function api<T>(request: APIRequestContext, path: string): Promise<T> {
  const r = await request.get(`${API}${path}`);
  expect(r.ok(), path).toBeTruthy();
  return (await r.json()) as T;
}
async function firstDataset(request: APIRequestContext) {
  const { datasets } = await api<{ datasets: string[] }>(request, "/api/datasets");
  expect(datasets.length).toBeGreaterThan(0);
  return datasets;
}

test("services: the directory of the chosen dataset, with its edge path", async ({ page, request }) => {
  const [dataset] = await firstDataset(request);
  const d = await api<{ services: { id: string; edge_path: boolean }[]; edge_path: (string | string[])[] }>(request, `/services?dataset=${encodeURIComponent(dataset!)}`);
  await signIn(page, "sre");
  await page.goto("/services");
  await expect(page.getByTestId("dataset-select")).toHaveValue(dataset!);
  await expect(page.getByTestId("service-table").locator("tbody tr")).toHaveCount(d.services.length);
  for (const hop of d.edge_path.flat()) await expect(page.getByTestId("edge-path")).toContainText(hop);
  const off = d.services.find((s) => !s.edge_path);
  if (off) await expect(page.getByTestId("service-table").locator(`tr[data-service="${off.id}"]`)).toContainText("Off path");
  await page.goto("/services?dataset=corrected/no-such-dataset");
  await expect(page.getByText("no dataset corrected/no-such-dataset")).toBeVisible();
});

test("SLO: the page shows what the backend computed, for every listed dataset", async ({ page, request }) => {
  const datasets = await firstDataset(request);
  await signIn(page, "sre");
  for (const dataset of datasets.slice(0, 3)) {
    const [set, name] = dataset.split("/");
    const r = await api<{ indicator: { error_rate_text: string; burn: { text: string } }; ladder: { alert?: { route: string }; firing: number[]; tiers: unknown[] }; exclusions: { rule: string; removed: number }[] }>(request, `/api/datasets/${set}/${name}/slo`);
    await page.goto(`/slo?dataset=${encodeURIComponent(dataset)}`);
    await expect(page.getByTestId("backend-indicator")).toContainText(r.indicator.error_rate_text);
    await expect(page.getByTestId("backend-burn")).toHaveText(r.indicator.burn.text);
    await expect(page.getByTestId("backend-firing")).toHaveText(`${r.ladder.firing.length} of ${r.ladder.tiers.length}`);
    if (r.ladder.alert) await expect(page.getByTestId("backend-decision")).toHaveAttribute("data-route", r.ladder.alert.route);
    for (const e of r.exclusions) await expect(page.getByTestId(`backend-removed-${e.rule}`)).toContainText(e.removed.toLocaleString("en-US"));
  }
});

test("SLO: what-if objective and policy come from the backend; bad input is refused, not replaced", async ({ page, request }) => {
  const [dataset] = await firstDataset(request);
  const [set, name] = dataset!.split("/");
  const policy = await api<{ objective_text: string; tier_comparison: string; ladder: { tier: number; action: string }[] }>(request, "/slo");
  const whatIf = await api<{ objective_text: string; indicator: { burn: { text: string } } }>(request, `/api/datasets/${set}/${name}/slo?objective=0.99`);
  await signIn(page, "sre");
  await page.goto(`/slo?dataset=${encodeURIComponent(dataset!)}`);
  await expect(page.getByTestId("policy-objective")).toHaveText(policy.objective_text);
  await expect(page.getByTestId("policy-comparison")).toHaveText(policy.tier_comparison);
  for (const t of policy.ladder) await expect(page.getByTestId("slo-policy").locator(`tr[data-tier="${t.tier}"]`)).toContainText(t.action);

  await page.getByTestId("backend-objective").fill("0.99");
  await page.getByTestId("backend-apply").click();
  await expect(page).toHaveURL(/objective=0\.99/);
  await expect(page.getByTestId("backend-objective-text")).toHaveText(whatIf.objective_text);
  await expect(page.getByTestId("backend-burn")).toHaveText(whatIf.indicator.burn.text);

  await page.goto(`/slo?dataset=${encodeURIComponent(dataset!)}&objective=1.5`);
  await expect(page.getByText("objective must be above 0").first()).toBeVisible();
  await page.goto("/slo?dataset=corrected/no-such-dataset");
  await expect(page.getByText("no dataset corrected/no-such-dataset").first()).toBeVisible();
});

test("SLO: one entry per service in the directory, with its basis", async ({ page, request }) => {
  const [dataset] = await firstDataset(request);
  const [set, name] = dataset!.split("/");
  const r = await api<{ services: { service: string; basis: string; internal_metrics: { id: string }[] }[] }>(request, `/api/datasets/${set}/${name}/services`);
  await signIn(page, "sre");
  await page.goto(`/slo?dataset=${encodeURIComponent(dataset!)}`);
  const table = page.getByTestId("service-slos");
  await expect(table.locator("tbody tr")).toHaveCount(r.services.length);
  for (const s of r.services) await expect(table.locator(`tr[data-service="${s.service}"]`)).toHaveAttribute("data-basis", s.basis);
  const withMetric = r.services.find((s) => s.internal_metrics.length);
  if (withMetric) await expect(table.locator(`tr[data-service="${withMetric.service}"]`)).toContainText(withMetric.internal_metrics[0]!.id);
});

test("observations: every stored log, span and metric id is shown for the dataset", async ({ page, request }) => {
  const [dataset] = await firstDataset(request);
  const o = await api<{ logs: { id: string }[]; spans: { id: string }[]; metrics: { id: string; name: string }[] }>(request, `/observations?dataset=${encodeURIComponent(dataset!)}`);
  await signIn(page, "sre");
  await page.goto(`/observations?dataset=${encodeURIComponent(dataset!)}&tab=logs`);
  for (const l of o.logs) await expect(page.getByTestId("obs-logs")).toContainText(l.id);
  await page.getByTestId("obs-tab-traces").click();
  for (const s of o.spans) await expect(page.getByTestId("obs-traces")).toContainText(s.id);
  await page.getByTestId("obs-tab-metrics").click();
  for (const m of o.metrics) await expect(page.getByTestId("obs-metrics")).toContainText(m.id);
});

test("revisions: the dataset revisions, filtered by object on the backend", async ({ page, request }) => {
  const [dataset] = await firstDataset(request);
  const all = await api<{ total: number; revisions: { id: string; object: string; commit_sha: string | null }[] }>(request, `/revisions?dataset=${encodeURIComponent(dataset!)}`);
  await signIn(page, "sre");
  await page.goto(`/revisions?dataset=${encodeURIComponent(dataset!)}`);
  await expect(page.getByTestId("revision-table").locator("tbody tr")).toHaveCount(all.total);
  const objects = [...new Set(all.revisions.map((v) => v.object))];
  if (objects.length > 1) {
    const one = objects[0]!;
    const filtered = await api<{ total: number; revisions: { id: string }[] }>(request, `/revisions?dataset=${encodeURIComponent(dataset!)}&object=${encodeURIComponent(one)}`);
    await page.getByTestId("rev-object").selectOption(one);
    await page.getByTestId("dataset-apply").click();
    await expect(page).toHaveURL(/object=/);
    await expect(page.getByTestId("revision-table").locator("tbody tr")).toHaveCount(filtered.total);
    const other = all.revisions.find((v) => v.object !== one);
    if (other) await expect(page.getByTestId("revision-table")).not.toContainText(other.id);
  }
});

test("diagnosis: severity, alert, amplification and attribution as the backend returned them", async ({ page, request }) => {
  type Diag = {
    severity: { level: string | null; reasons: string[] };
    alert: { route: string };
    indicator: { error_rate_text: string };
    attribution: { confidence: string };
    amplification: { failed_attempt_rate_text: string; attempts_per_failed_request: number | null; load_amplification_text: string };
    proposal: unknown;
  };
  await signIn(page, "sre");
  for (const dataset of await firstDataset(request)) {
    const d = await api<Diag>(request, `/api/datasets/${dataset}/diagnosis`);
    await page.goto(`/diagnosis?dataset=${encodeURIComponent(dataset)}`);
    const sev = page.getByTestId("diag-severity");
    await expect(sev).toHaveAttribute("data-level", d.severity.level ?? "none");
    for (const r of d.severity.reasons) await expect(sev).toContainText(r);
    await expect(page.getByTestId("diag-alert")).toHaveAttribute("data-route", d.alert.route);
    await expect(page.getByTestId("diag-error-rate")).toHaveText(d.indicator.error_rate_text);
    await expect(page.getByTestId("amp-failed-rate")).toHaveText(d.amplification.failed_attempt_rate_text);
    await expect(page.getByTestId("amp-per-failed")).toHaveText(String(d.amplification.attempts_per_failed_request ?? "undefined"));
    await expect(page.getByTestId("amp-load")).toHaveText(d.amplification.load_amplification_text);
    await expect(page.getByTestId("attr-confidence")).toContainText(d.attribution.confidence);
    if (!d.proposal) await expect(page.getByTestId("proposal-none")).toBeVisible();
  }
});

test("investigation: verdict, six stages, and no safety chain invented when the API sends none", async ({ page, request }) => {
  type Diag = { severity: { level: string | null }; safety?: unknown };
  await signIn(page, "sre");
  const [dataset] = await firstDataset(request);
  const d = await api<Diag>(request, `/api/datasets/${dataset}/diagnosis`);
  await page.goto(`/diagnosis?dataset=${encodeURIComponent(dataset!)}`);
  await expect(page.getByTestId("verdict")).toBeVisible();
  const rail = page.getByRole("navigation", { name: "Investigation stages" });
  await expect(rail.getByRole("link")).toHaveCount(6);
  for (const id of ["detect", "impact", "evidence", "cause", "safety", "decide"]) await expect(page.locator(`section#${id}`)).toBeVisible();
  if (d.severity.level) await expect(page.getByTestId("verdict")).toContainText(d.severity.level);
  if (d.safety === undefined) await expect(page.getByTestId("safety-absent")).toBeVisible();
  else await expect(page.getByTestId("safety-absent")).toHaveCount(0);
});

test("audit: entity history for an incident", async ({ page, request }) => {
  const { A } = await caseIds(request);
  await signIn(page, "sre");
  await page.goto("/audit");
  await page.getByTestId("audit-entity").fill(A!);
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
