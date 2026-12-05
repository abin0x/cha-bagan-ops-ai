import { expect, test } from "@playwright/test";

/**
 * The console as judges run it: only the Django backend, no stub fallback. Paths the
 * backend does not serve yet must say so; nothing may be filled in from elsewhere.
 * Incidents run on the Django session API here (CHABAGAN_API_MODE=django): django-incidents.spec.ts.
 */
const WEB = `http://localhost:${process.env.BACKEND_ONLY_WEB_PORT ?? 3001}`;
const API = `http://127.0.0.1:${process.env.CHABAGAN_E2E_BACKEND_ONLY_API_PORT ?? 8001}`;

test("signed out, the console lands on a served page and offers the backend sign-in", async ({ page }) => {
  await page.goto(`${WEB}/`);
  await expect(page).toHaveURL(/\/diagnosis/);
  await expect(page.getByTestId("dj-sign-in-link")).toBeVisible();
  await expect(page.getByTestId("verdict")).toBeVisible();
  await expect(page.getByTestId("diag-severity")).toBeVisible();
  await page.goto(`${WEB}/slo`);
  await expect(page.getByTestId("backend-indicator")).toBeVisible();
  await expect(page.getByTestId("slo-policy")).toBeVisible();
});

test("paths the backend does not serve show 'not available yet', never stub data", async ({ page }) => {
  for (const [path, endpoint] of [
    ["/overview", "/overview"],
    ["/audit", "/history"],
    ["/agent", "/agent"],
    ["/replays", "/replays"],
  ] as const) {
    await page.goto(`${WEB}${path}`);
    const notServed = page.getByTestId("read-not-served").first();
    await expect(notServed, path).toBeVisible();
    await expect(notServed).toContainText(`GET ${endpoint}`);
  }
});

test("served contract paths render from the backend", async ({ page, request }) => {
  const { datasets } = (await (await request.get(`${API}/api/datasets`)).json()) as { datasets: string[] };
  const dataset = datasets[0]!;
  const svc = (await (await request.get(`${API}/services?dataset=${encodeURIComponent(dataset)}`)).json()) as { services: unknown[] };
  await page.goto(`${WEB}/services?dataset=${encodeURIComponent(dataset)}`);
  await expect(page.getByTestId("service-table").locator("tbody tr")).toHaveCount(svc.services.length);
  await page.goto(`${WEB}/observations?dataset=${encodeURIComponent(dataset)}`);
  await expect(page.getByTestId("obs-requests")).toBeVisible();
  await page.goto(`${WEB}/revisions?dataset=${encodeURIComponent(dataset)}`);
  await expect(page.getByTestId("revision-table")).toBeVisible();
  await page.goto(`${WEB}/diagnosis?dataset=${encodeURIComponent(dataset)}`);
  await expect(page.getByTestId("diag-severity")).toBeVisible();
  await expect(page.getByTestId("diag-amplification")).toBeVisible();
  await page.goto(`${WEB}/platform-health`);
  await expect(page.getByTestId("backend-ready")).toHaveText("Ready");
});

test("overview without GET /overview: a triage board with one live diagnosis per dataset of the chosen set", async ({ page, request }) => {
  const { datasets } = (await (await request.get(`${API}/api/datasets`)).json()) as { datasets: string[] };
  const set = datasets[0]!.split("/")[0]!;
  const inSet = datasets.filter((id) => id.startsWith(`${set}/`));
  await page.goto(`${WEB}/overview?set=${encodeURIComponent(set)}`);
  await expect(page.getByTestId("read-not-served")).toContainText("GET /overview");
  const rows = page.getByTestId("triage-table").locator("tbody tr");
  await expect(rows).toHaveCount(inSet.length);
  await expect(rows.first().getByRole("link")).toHaveAttribute("href", `/diagnosis?dataset=${encodeURIComponent(inSet[0]!)}`);
});
