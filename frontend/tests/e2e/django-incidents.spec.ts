import { expect, test, type Page } from "@playwright/test";

/**
 * One incident from start to close on the Django session API (CHABAGAN_API_MODE=django), against the
 * backend-only stub that emulates backend/entrypoints/api/handoff.py: form sign-in with CSRF, named
 * operators, capability-gated commands with idempotency keys, and a worker that moves the phases.
 */
const WEB = `http://localhost:${process.env.BACKEND_ONLY_WEB_PORT ?? 3001}`;
const API = `http://127.0.0.1:${process.env.CHABAGAN_E2E_BACKEND_ONLY_API_PORT ?? 8001}`;
const DATASET = "corrected/scenario-A";

async function signIn(page: Page, username: string, password = "demo-password") {
  await page.goto(`${WEB}/sign-in?next=/incidents`);
  await page.getByTestId("dj-username").fill(username);
  await page.getByTestId("dj-password").fill(password);
  await page.getByTestId("dj-sign-in-submit").click();
  if (password === "demo-password") await expect(page.getByTestId("dj-operator-name")).toHaveText(username);
}

async function signOut(page: Page) {
  await page.getByTestId("dj-sign-out").click();
  await expect(page).toHaveURL(/\/sign-in/);
}

const phase = (page: Page) => page.getByTestId("dj-phase");

test.beforeEach(async ({ request }) => {
  await request.post(`${API}/__reset`);
});

test("an SRE and a platform engineer take one incident from start to close", async ({ page }) => {
  test.setTimeout(120_000);

  // Signed out: incidents ask for the backend sign-in, and a wrong password is refused.
  await page.goto(`${WEB}/incidents`);
  await expect(page.getByTestId("dj-needs-sign-in")).toBeVisible();
  await signIn(page, "alice", "wrong");
  await expect(page.getByTestId("dj-sign-in-error")).toContainText("not accepted");

  // SRE signs in: name and role in the header, start form with the backend's datasets.
  await signIn(page, "alice");
  await expect(page).toHaveURL(/\/incidents$/);
  await expect(page.getByTestId("dj-operator-name")).toHaveText("alice");
  await expect(page.getByTestId("dj-operator-role")).toHaveText("On-call SRE");
  await expect(page.getByTestId("dj-empty")).toBeVisible();
  await page.getByTestId("dj-dataset").selectOption(DATASET);
  await page.getByTestId("dj-start-submit").click();
  await expect(page).toHaveURL(/\/incidents\/[0-9a-f-]{36}$/);
  const detailUrl = page.url();

  // The worker finishes the investigation; the page follows it.
  await expect(phase(page)).toHaveText("AWAITING_REVIEW", { timeout: 15_000 });
  await expect(page.getByTestId("dj-status")).toHaveText("Attributed");
  await expect(page.getByTestId("dj-steps").locator('[aria-current="step"]')).toHaveText("Attributed");

  // Cited evidence links to Observations and Revisions for the same dataset.
  const finding = page.getByTestId("dj-finding");
  await expect(finding.getByRole("link", { name: "LOG-A1" })).toHaveAttribute("href", `/observations?dataset=${encodeURIComponent(DATASET)}&tab=logs&id=LOG-A1`);
  await expect(finding.getByRole("link", { name: "SPN-A3" })).toHaveAttribute("href", /tab=traces&id=SPN-A3/);
  await expect(finding.getByRole("link", { name: "CFG-014" }).first()).toHaveAttribute("href", /\/revisions\?dataset=/);

  // A stale revision is refused with the backend's code and reason.
  await page.route("**/attribution", async (route) => {
    const body = JSON.parse(route.request().postData() ?? "{}");
    await route.continue({ postData: JSON.stringify({ ...body, finding_revision: 99 }) });
  }, { times: 1 });
  await page.getByTestId("dj-review-submit").click();
  await expect(page.getByTestId("dj-error-code")).toHaveText("stale-revision");
  await expect(page.getByTestId("dj-outcome")).toContainText("HTTP 409");

  // The SRE confirms the finding; release is not theirs to do.
  await page.getByTestId("dj-decision-confirm").check();
  await page.getByTestId("dj-review-submit").click();
  await expect(page.getByTestId("dj-review-result")).toContainText("confirm by alice (sre)");
  await expect(phase(page)).toHaveText("PROPOSED", { timeout: 15_000 });
  await expect(page.getByTestId("dj-patch")).toContainText("maxConnections");
  await expect(page.getByTestId("dj-release")).toHaveCount(0);
  await expect(page.getByTestId("dj-no-action")).toBeVisible();

  // Platform engineer releases the proposal and approves the pull request.
  await signOut(page);
  await signIn(page, "morgan");
  await expect(page.getByTestId("dj-operator-role")).toHaveText("Platform engineer");
  await expect(page.getByTestId("dj-incident")).toHaveCount(1);
  await page.goto(detailUrl);
  await expect(page.getByTestId("dj-review-submit")).toHaveCount(0);
  // The safety chain holds the release on a recent human change until the platform engineer names it.
  await expect(page.getByTestId("dj-holds")).toContainText("human_recency");
  await expect(page.getByTestId("dj-release")).toBeDisabled();
  await page.getByTestId("dj-hold-human_recency").check();
  const released = page.waitForRequest((req) => req.url().endsWith("/actions") && req.method() === "POST");
  await page.getByTestId("dj-release").click();
  expect(JSON.parse((await released).postData() ?? "{}").acknowledged_holds).toEqual(["human_recency"]);
  await expect(phase(page)).toHaveText("AWAITING_H2", { timeout: 15_000 });
  // Worker steps that arrive while the page is open are announced as toasts.
  await expect(page.getByTestId("dj-toast").filter({ hasText: /Pull request PR-\d+ opened/ })).toBeVisible();
  await expect(page.getByTestId("dj-diff")).toContainText("+        maxConnections: 200");
  await expect(page.getByTestId("dj-pr")).toContainText("infra/mesh");

  // The approval reaches the backend but its answer is lost; pressing again replays the same key.
  await page.route("**/approvals", async (route) => {
    await route.fetch();
    await route.abort();
  }, { times: 1 });
  await page.getByTestId("dj-approve-rationale").fill("Diff only reverts CFG-014");
  await page.getByTestId("dj-approve").click();
  await expect(page.getByTestId("dj-error-code")).toHaveText("unreachable");
  await page.getByTestId("dj-approve").click();
  await expect(page.getByTestId("dj-outcome")).toContainText("Already applied");

  // CI, merge, apply and the five healthy minutes come from the worker.
  await expect(page.getByTestId("dj-ci")).toContainText("passed", { timeout: 15_000 });
  await expect(phase(page)).toHaveText("AWAITING_H3", { timeout: 20_000 });
  await expect(page.getByTestId("dj-toast").filter({ hasText: "of 5 healthy" }).last()).toBeVisible();
  await expect(page.getByTestId("dj-healthy")).toHaveText("5");
  await expect(page.getByTestId("dj-verification")).toContainText("of 5 healthy minutes");
  await expect(page.getByTestId("dj-merge")).not.toContainText("not merged");
  await expect(page.getByTestId("dj-acknowledge")).toHaveCount(0);

  // The SRE acknowledges the measured recovery and closes.
  await signOut(page);
  await signIn(page, "alice");
  await page.goto(detailUrl);
  await page.getByTestId("dj-resolve-rationale").fill("Five healthy minutes on payments-api");
  await page.getByTestId("dj-acknowledge").click();
  await expect(page.getByTestId("dj-close")).toBeVisible();
  await page.getByTestId("dj-resolve-rationale").fill("Recovered");
  await page.getByTestId("dj-close").click();
  await expect(phase(page)).toHaveText("CLOSED");
  await expect(page.getByTestId("dj-status")).toHaveText("Resolved");
  await expect(page.getByTestId("dj-closure")).toContainText("alice");
  const history = page.getByTestId("dj-history");
  await expect(history.getByTestId("dj-event").first()).toContainText("Incident closed");
  await expect(history).toContainText("Merge approved");
  await expect(history).toContainText("platform");

  // The list shows dataset, status, phase, priority and scope as the backend reports them.
  await page.goto(`${WEB}/incidents`);
  const row = page.getByTestId("dj-incident").first();
  await expect(row.getByTestId("dj-incident-link")).toHaveText(DATASET);
  await expect(row.getByTestId("dj-status")).toHaveText("Resolved");
  await expect(row.getByTestId("dj-list-phase")).toHaveText("CLOSED");
  await expect(row.getByTestId("dj-priority")).toHaveText("P1");
  await expect(row.getByTestId("dj-scope")).toHaveText("payments-api");
});

test("an operator without an incident role is told so, and sees no commands", async ({ page }) => {
  await signIn(page, "sam");
  await expect(page.getByTestId("dj-operator-role")).toHaveText("No incident role");
  await expect(page.getByTestId("read-denied")).toBeVisible();
  await expect(page.getByTestId("dj-start")).toHaveCount(0);
});
