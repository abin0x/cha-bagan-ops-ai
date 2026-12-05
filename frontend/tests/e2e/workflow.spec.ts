import { expect, test } from "@playwright/test";
import { caseIds, incident, newSession, rawCommand, readIncident, resetStub, signIn } from "./helpers";

let C: Record<string, string> = {};

test.beforeEach(async ({ request }) => {
  await resetStub(request);
  C = await caseIds(request);
});

test("A end to end: confirm → approve → execute → merge approval → applied → covered hold → verification → human closure", async ({ browser }) => {
  const sre = await newSession(browser, "sre");
  const plat = await newSession(browser, "platform");
  const p = sre.page;

  await p.goto(`/incidents/${C.A}`);
  // closure not possible yet
  await expect(p.getByTestId("close-incident").locator("button")).toBeDisabled();
  await p.getByTestId("confirm-attribution").locator("button").click();
  await p.getByLabel("Rationale (recorded with your name)").fill("UO at source with no destination span.");
  await p.getByTestId("confirm-attribution-submit").click();
  await expect(p.getByTestId("operator-finding")).toContainText("On-call SRE");
  await expect(p.getByTestId("incident-header").getByTestId("attribution")).toHaveText("Attribution confirmed");

  // SRE cannot approve: server capability says why
  await expect(p.getByTestId("approve-revision").locator("button")).toBeDisabled();
  await expect(p.getByTestId("approve-revision")).toContainText("cannot approve");

  const q = plat.page;
  await q.goto(`/incidents/${C.A}`);
  await q.getByTestId("approve-revision").locator("button").click();
  await q.getByTestId("approve-revision").getByLabel("Rationale (recorded with your name)").fill("Exact two-field revert reviewed.");
  // double click: one logical command
  await q.getByTestId("approve-revision-submit").dblclick();
  await q.getByTestId("execute-action").locator("button").click();
  await q.getByTestId("execute-action").getByLabel("Rationale (recorded with your name)").fill("Release the approved revert.");
  await q.getByTestId("execute-action-submit").dblclick();
  await expect(q.getByTestId("approve-merge")).toBeVisible({ timeout: 20_000 });
  await q.getByTestId("approve-merge").locator("button").click();
  await q.getByTestId("approve-merge").getByLabel("Rationale (recorded with your name)").fill("CI green; diff matches.");
  await q.getByTestId("approve-merge-submit").click();

  await p.reload();
  await expect(p.getByTestId("verify-applied")).toContainText("Yes", { timeout: 20_000 });
  await expect(p.getByTestId("verify-closure")).toContainText("Eligible", { timeout: 30_000 });
  await expect(p.getByTestId("close-incident").locator("button")).toBeDisabled();
  await p.getByTestId("record-verification").locator("button").click();
  await p.getByTestId("record-verification").getByLabel("Rationale (recorded with your name)").fill("Cause removed, revision applied, hold passed.");
  await p.getByTestId("record-verification-submit").click();
  await expect(p.getByTestId("verify-recorded")).toContainText("On-call SRE");
  await p.getByTestId("close-incident").locator("button").click();
  await p.getByTestId("close-incident").getByLabel("Rationale (recorded with your name)").fill("Cause removed; 5 healthy covered minutes.");
  await p.getByTestId("close-incident-submit").click();
  await expect(p.getByTestId("incident-header").getByTestId("lifecycle")).toHaveText(/Resolved/);
  await expect(p.getByTestId("verify-closure")).toContainText("Closed by On-call SRE");

  const inc = await readIncident(p, `${C.A}`);
  const dispatched = inc.events.filter((e: { type: string }) => e.type === "action.dispatched");
  expect(dispatched).toHaveLength(1);
  expect(inc.plan.effect_id).toEqual(expect.any(String));
  await sre.ctx.close();
  await plat.ctx.close();
});

test("early closure is refused server-side and recorded", async ({ page }) => {
  await signIn(page, "sre");
  await page.goto(`/incidents/${C.A}`);
  const r = await rawCommand(page, `/incidents/${C.A}/closure`, { rationale: "trying early" }, "early-close-0001");
  expect(r.status).toBe(409);
  expect(r.body.error).toBe("verification-missing");
  const inc = await readIncident(page, `${C.A}`);
  expect(inc.events.at(-1).type).toBe("closure.refused");
});

test("roles: manager sees state but every command is disabled and refused by the API", async ({ page }) => {
  await signIn(page, "manager");
  await page.goto(`/incidents/${C.A}`);
  await expect(page.getByTestId("impact-panel")).toBeVisible();
  await expect(page.getByTestId("confirm-attribution").locator("button")).toBeDisabled();
  await expect(page.getByTestId("confirm-attribution")).toContainText("read-only");
  const r = await rawCommand(page, `/incidents/${C.A}/attribution`, { decision: "confirm", rationale: "forced by test" }, "manager-forced-01");
  expect(r.status).toBe(403);
});

test("roles: service owner scope hides out-of-scope incidents and denies direct access", async ({ page }) => {
  await signIn(page, "owner");
  await expect(page.getByText(/outside your service scope hidden/)).toBeVisible();
  await page.goto(`/incidents/${C.C}`);
  await expect(page.getByTestId("read-denied")).toBeVisible();
});

test("idempotency: same key replays stored result; same key with changed arguments conflicts; missing CSRF refused", async ({ page }) => {
  await signIn(page, "sre");
  await page.goto(`/incidents/${C.E}`);
  const body = { op: "autonomy", level: "L1", rationale: "lower autonomy" };
  const a = await rawCommand(page, `/incidents/${C.E}`, body, "same-key-0001", "PATCH");
  const b = await rawCommand(page, `/incidents/${C.E}`, body, "same-key-0001", "PATCH");
  expect(a.status).toBe(200);
  expect(b.status).toBe(200);
  expect(b.body.replayed).toBe(true);
  expect(b.body.event_seq).toBe(a.body.event_seq);
  const c = await rawCommand(page, `/incidents/${C.E}`, { op: "autonomy", level: "L0", rationale: "lower autonomy" }, "same-key-0001", "PATCH");
  expect(c.status).toBe(409);
  expect(c.body.error).toBe("idempotency-conflict");
  const noCsrf = await page.evaluate(async (id) => (await fetch(`/api/incidents/${id}`, { method: "PATCH", headers: { "idempotency-key": "nocsrf-0001", "content-type": "application/json" }, body: JSON.stringify({ op: "stop-agent", rationale: "no csrf" }) })).status, C.E);
  expect(noCsrf).toBe(403);
});

test("plan edit creates a new revision and invalidates approval (B: expired approval)", async ({ page, request }) => {
  await signIn(page, "platform");
  await page.goto(`/incidents/${C.B}`);
  const plan = page.getByTestId(`plan-${(await incident(request, C.B)).plan.id}`);
  await expect(plan.getByTestId("approval")).toContainText("Expired");
  await expect(plan.getByTestId("plan-revision")).toHaveText("1");
  await plan.getByTestId("edit-plan").locator("button").click();
  await plan.getByLabel("canary_weight").fill("5");
  await plan.getByTestId("edit-plan").getByLabel("Rationale (recorded with your name)").fill("Keep 5% for diagnosis.");
  await plan.getByTestId("edit-plan-submit").click();
  await expect(plan.getByTestId("plan-revision")).toHaveText("2");
  await expect(plan.getByTestId("approval")).toContainText("Invalidated");
  // approving the old revision is refused as stale
  const old = await rawCommand(page, `/incidents/${C.B}/approvals`, { decision: "approve", stage: "plan", plan_revision: 1, digest: "sha256:old", rationale: "stale approve" }, "stale-approve-01");
  expect(old.status).toBe(409);
});

test("F holds at human-recency and emergency guards with the editor named", async ({ page }) => {
  await signIn(page, "sre");
  await page.goto(`/incidents/${C.F}`);
  const chain = page.getByTestId("guard-chain");
  await expect(chain).toContainText("held at guard 1");
  await expect(chain.locator('li[data-guard="human-recency"]')).toContainText("22 minutes ago");
  await expect(chain.locator('li[data-guard="emergency"]')).toHaveAttribute("data-outcome", "hold");
  await expect(page.getByTestId("config-delta")).toContainText("CHG-EMR-0711");
  await expect(page.getByTestId("config-delta")).toContainText("Second platform engineer");
});

test("G: refused direct write, escalation, named human resume before the Git path", async ({ page, request }) => {
  await signIn(page, "sre");
  await page.goto(`/incidents/${C.G}`);
  await expect(page.getByTestId(`plan-${(await incident(request, C.G)).plan.id}`).getByTestId("plan-status")).toHaveText(/Refused/);
  await expect(page.getByTestId("event-timeline")).toContainText("Competing writes issued: 0");
  await page.getByTestId("resume-planning").locator("button").click();
  await page.getByTestId("resume-planning").getByLabel("Rationale (recorded with your name)").fill("Use the Git path.");
  await page.getByTestId("resume-planning-submit").click();
  await expect(page.getByTestId("incident-header").getByTestId("lifecycle")).toHaveText(/Awaiting approval/);
  await expect(page.getByTestId("event-timeline")).toContainText("incident.resumed");
});

test("H escalates once; M stays open with a held next plan; R shows guard rejections", async ({ page, request }) => {
  await signIn(page, "sre");
  await page.goto(`/incidents/${C.H}`);
  await expect(page.getByTestId("event-timeline").locator('li[data-type="incident.escalated"]')).toHaveCount(1);
  await page.goto(`/incidents/${C.M}`);
  await expect(page.getByTestId("verify-applied")).toContainText("Yes");
  await expect(page.getByTestId("verify-symptom")).toContainText("Not recovered");
  await expect(page.getByTestId(`plan-${(await incident(request, C.M)).next_plan.id}`).getByTestId("plan-status")).toHaveText("Held");
  await expect(page.getByTestId("scoped-merchants")).toContainText("M-1007");
  await page.goto(`/incidents/${C.R}`);
  await expect(page.getByTestId("degraded")).toContainText("Rules baseline");
  await page.getByRole("tab", { name: /Agent trajectory/ }).click();
  await expect(page.getByTestId("trajectory").locator('li[data-rejected="true"]')).toHaveCount(4);
  await expect(page.getByTestId("trajectory")).toContainText("step-budget-exhausted");
});

test("kill switch drops incidents to L0 and blocks approval", async ({ browser }) => {
  const sre = await newSession(browser, "sre");
  await sre.page.getByTestId("kill-switch-open").click();
  await sre.page.getByLabel("Reason (recorded with your name)").fill("Drill: stop all writes.");
  await sre.page.getByTestId("kill-switch-confirm").click();
  await expect(sre.page.getByTestId("kill-banner")).toBeVisible();
  await sre.ctx.close();
  const plat = await newSession(browser, "platform");
  const p = plat.page;
  await p.goto(`/incidents/${C.B}`);
  await expect(p.getByTestId("decision-panel").getByTestId("autonomy")).toContainText("L0");
  await expect(p.getByTestId("approve-revision")).toContainText("Kill switch active");
  await plat.ctx.close();
});

test("an older poll response never moves the timeline backwards", async ({ page }) => {
  await signIn(page, "sre");
  await page.goto(`/incidents/${C.A}`);
  const stale = await readIncident(page, `${C.A}`);
  await page.getByTestId("confirm-attribution").locator("button").click();
  await page.getByLabel("Rationale (recorded with your name)").fill("confirm for race test");
  await page.getByTestId("confirm-attribution-submit").click();
  await expect(page.getByTestId("incident-header").getByTestId("attribution")).toHaveText("Attribution confirmed");
  const v = Number(await page.getByTestId("incident-workspace").getAttribute("data-version"));
  await page.route(`**/api/incidents/${C.A}`, (route) => route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(stale) }));
  await page.waitForTimeout(6000); // one poll cycle answered with the older projection
  await expect(page.getByTestId("incident-header").getByTestId("attribution")).toHaveText("Attribution confirmed");
  expect(Number(await page.getByTestId("incident-workspace").getAttribute("data-version"))).toBe(v);
});

test("the 409s are distinct: approval missing, human change recent, invalid transition; replayed action applies once", async ({ browser, request }) => {
  const plat = await newSession(browser, "platform");
  const p = plat.page;
  // Repo example (examples/api/action-refused.json): execute without approval on a target a human changed minutes ago.
  const missing = await rawCommand(p, `/incidents/${C.F}/actions`, { plan_id: (await incident(request, C.F)).plan.id, action: "roll_back", target: "DestinationRule/payments-api", rationale: "agent tries" }, "revert-ledger-maxconn");
  expect(missing.status).toBe(409);
  expect(missing.body.error).toBe("approval-missing");
  expect(missing.body.approver_role).toBe("platform");
  expect(missing.body.human_change).toContain("22 minutes ago");
  const after = await readIncident(p, `${C.F}`);
  expect(after.events.at(-1).type).toBe("action.refused");

  // Approve and execute A, then replay the same key and try a fresh key.
  const sre = await newSession(browser, "sre");
  await rawCommand(sre.page, `/incidents/${C.A}/attribution`, { decision: "confirm", rationale: "UO at source" }, "confirm-a-0001");
  const a = await readIncident(p, `${C.A}`);
  const ok = await rawCommand(p, `/incidents/${C.A}/approvals`, { decision: "approve", stage: "plan", plan_revision: a.plan.revision, digest: a.plan.digest, rationale: "exact revert" }, "approve-a-0001");
  expect(ok.status).toBe(200);
  const exec = { plan_id: a.plan.id, action: "roll_back", rationale: "release it" };
  const first = await rawCommand(p, `/incidents/${C.A}/actions`, exec, "execute-a-0001");
  const replay = await rawCommand(p, `/incidents/${C.A}/actions`, exec, "execute-a-0001");
  expect(first.status).toBe(200);
  expect(replay.body.replayed).toBe(true);
  expect(replay.body.effect_id).toBe(first.body.effect_id);
  const again = await rawCommand(p, `/incidents/${C.A}/actions`, exec, "execute-a-0002");
  expect(again.status).toBe(409);
  expect(again.body.error).toBe("invalid-transition");
  const inc = await readIncident(p, `${C.A}`);
  expect(inc.events.filter((e: { type: string }) => e.type === "action.dispatched")).toHaveLength(1);
  expect(inc.events.filter((e: { type: string }) => e.type === "action.replayed")).toHaveLength(1);

  // Field validation comes first, and names the field.
  const bad = await rawCommand(p, `/incidents/${C.A}/attribution`, { decision: "maybe", rationale: "x" }, "bad-field-0001");
  expect(bad.status).toBe(422);
  expect(bad.body.field).toBe("decision");
  const unknown = await rawCommand(p, "/incidents/INC-9999/attribution", { decision: "confirm", rationale: "nope" }, "unknown-0001");
  expect(unknown.status).toBe(404);
  await plat.ctx.close();
  await sre.ctx.close();
});
