import { readFile } from "node:fs/promises";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import type { CommandInput, CommandReceipt, IncidentProjection } from "../src/lib/models";

async function establish(request: APIRequestContext, role: string) {
  const response = await request.post("/api/demo/session", { data: { role } });
  expect(response.status()).toBe(201);
  expect(response.headers()["set-cookie"]).toContain("Path=/");
}

async function projection(request: APIRequestContext, id: string): Promise<IncidentProjection> {
  const response = await request.get(`/api/incidents/${id}`);
  expect(response.ok()).toBeTruthy();
  return response.json();
}

function intent(data: IncidentProjection, action: CommandInput["action"], rationale: string, args: CommandInput["arguments"] = {}): CommandInput {
  return { action, expectedSequence: data.sequence, expectedPlanRevision: data.plan.revision, scope: data.scope, rationale, arguments: args };
}

async function decisionForm(page: Page, action: string, rationale: string) {
  await page.getByRole("button", { name: action, exact: true }).click();
  const dialog = page.getByRole("dialog", { name: action });
  await dialog.getByLabel("Rationale").fill(rationale);
  return dialog;
}

test("live command survives a lost response and appears after server reload", async ({ page, browser }) => {
  await page.goto("/incidents");
  await expect(page.getByRole("heading", { name: "Incident access required" })).toBeVisible();
  await page.getByRole("button", { name: "Open test session" }).click();
  await expect(page.getByRole("link", { name: "A", exact: true })).toBeVisible();

  const before = await projection(page.request, "A");
  const initial = await page.goto("/incidents/A?evidence=a-edge");
  expect(initial?.headers()["cache-control"]).toContain("no-store");
  await expect(page.getByRole("dialog")).toContainText("Checkout edge outcomes");
  await page.keyboard.press("Escape");

  const viewer = await browser.newContext();
  await establish(viewer.request, "viewer");
  const viewerPage = await viewer.newPage();
  await viewerPage.goto("/incidents/A");
  await expect(viewerPage.getByRole("button", { name: "Confirm attribution" })).toHaveCount(0);
  const viewerData = await projection(viewer.request, "A");
  const refused = await viewer.request.post("/api/incidents/A/commands", {
    headers: { "Idempotency-Key": "viewer-refusal", "X-CSRF-Token": viewerData.csrfToken },
    data: intent(viewerData, "confirm-attribution", "Viewer session cannot confirm."),
  });
  expect(refused.status()).toBe(403);
  await viewer.close();

  let posts = 0;
  let key: string | undefined;
  await page.route("**/api/incidents/A/commands", async (route) => {
    posts += 1;
    key = route.request().headers()["idempotency-key"];
    const committed = await route.fetch();
    expect(committed.status()).toBe(200);
    await route.abort("connectionreset");
  });
  const rationale = "Controller sync and the affected merchant's checkout onset align.";
  const form = await decisionForm(page, "Confirm attribution", rationale);
  await form.getByRole("button", { name: "Confirm attribution", exact: true }).dblclick();
  await expect.poll(async () => (await projection(page.request, "A")).sequence).toBe(before.sequence + 1);
  expect(posts).toBe(1);
  expect(key).toBeTruthy();
  await expect(page.getByText("Operator confirmed", { exact: true }).first()).toBeVisible();

  const receipt = await page.request.get(`/api/incidents/A/commands/${key}`);
  expect(receipt.status()).toBe(200);
  const recorded: CommandReceipt = await receipt.json();
  const duplicate = await page.request.post("/api/incidents/A/commands", {
    headers: { "Idempotency-Key": key!, "X-CSRF-Token": before.csrfToken },
    data: intent(before, "confirm-attribution", rationale),
  });
  expect(await duplicate.json()).toMatchObject({ id: recorded.id, duplicate: true });
  const after = await projection(page.request, "A");
  expect(after.events.filter((event) => event.id === recorded.id)).toHaveLength(1);
  expect(after.findings.decision?.actor).toBe("Farzana Noor");
  await page.reload();
  await expect(page.getByText("Farzana Noor", { exact: false }).first()).toBeVisible();
});

test("a new exact plan invalidates approval and older projections cannot replace it", async ({ page }) => {
  await establish(page.request, "sre");
  await page.goto("/incidents/F");
  const approval = await decisionForm(page, "Approve this revision", "Reviewed the scoped Git revert after the recent human change.");
  await expect(approval.getByRole("button", { name: "Approve this revision", exact: true })).toBeDisabled();
  await approval.getByRole("checkbox", { name: "I reviewed the exact scope and arguments" }).check();
  await approval.getByRole("button", { name: "Approve this revision", exact: true }).click();
  await expect.poll(async () => (await projection(page.request, "F")).plan.approval.state).toBe("Approved");
  const before = await projection(page.request, "F");
  const form = await decisionForm(page, "Edit plan", "Use the smaller rollback timeout for the reviewed scope.");
  await form.getByLabel(before.plan.fields[0].path).fill("1s");
  await form.getByRole("button", { name: "Edit plan", exact: true }).click();
  await expect.poll(async () => (await projection(page.request, "F")).plan.revision).toBe(before.plan.revision + 1);
  const after = await projection(page.request, "F");
  expect(after.plan.approval.state).toBe("Invalidated");
  expect(after.plan.fields[0].after).toBe("1s");
  expect(after.plan.arguments.to).toBe("1s");
  const conflict = await page.request.post("/api/incidents/F/commands", {
    headers: { "Idempotency-Key": "stale-plan", "X-CSRF-Token": before.csrfToken },
    data: intent(before, "edit-plan", "Old revision", { [`field:${before.plan.fields[0].path}`]: "3s" }),
  });
  expect(conflict.status()).toBe(409);
  await page.getByText("Exact arguments, risk and approval", { exact: true }).click();
  await expect(page.getByText("Invalidated", { exact: true })).toBeVisible();
  let staleReads = 0;
  await page.route("**/api/incidents/F", async (route) => {
    staleReads += 1;
    await route.fulfill({ json: before });
  });
  await expect.poll(() => staleReads, { timeout: 9000 }).toBeGreaterThan(0);
  await expect(page.getByText("Invalidated", { exact: true })).toBeVisible();

  await page.unroute("**/api/incidents/F");
  const rationale = "Keep this rationale while I review the change from the other operator.";
  const staleForm = await decisionForm(page, "Edit plan", rationale);
  const concurrent = await page.request.post("/api/incidents/F/commands", {
    headers: { "Idempotency-Key": "parallel-plan-edit", "X-CSRF-Token": after.csrfToken },
    data: intent(after, "edit-plan", "A concurrent review changed the timeout.", { [`field:${after.plan.fields[0].path}`]: "1500ms" }),
  });
  expect(concurrent.status()).toBe(200);
  await expect(staleForm.getByText("Review the updated incident before submitting.")).toBeVisible({ timeout: 10000 });
  await expect(staleForm.getByLabel("Rationale")).toHaveValue(rationale);
  await expect(staleForm).toContainText("1500ms");
  await expect(staleForm.getByRole("button", { name: "Edit plan", exact: true })).toBeDisabled();
});

test("scoped sessions, failed live reads and replay mutation refusal remain distinct", async ({ page }) => {
  await establish(page.request, "owner");
  await page.goto("/incidents/M");
  await expect(page.getByRole("heading", { name: "Insufficient permission" })).toBeVisible();
  await page.goto("/replays");
  await expect(page.getByRole("heading", { name: "Replays unavailable" })).toBeVisible();
  await page.goto("/platform-health?check=fastapi");
  await expect(page.getByRole("heading", { name: "Platform health" })).toBeVisible();
  expect((await page.request.post("/api/replays/m/commands", { data: {} })).status()).toBe(403);
});

test("the surviving replica reconciles a pending closure and refreshes the projection", async ({ page }) => {
  test.skip(process.env.CHA_TEST_REUSE_SERVER === "1", "Failover owns the acceptance server lifecycle.");
  await establish(page.request, "sre");
  const primary = Number(await readFile(".test-adapter/primary.pid", "utf8"));
  expect(primary).toBeGreaterThan(0);
  const primaryReady = await page.request.get("http://127.0.0.1:8911/readyz");
  expect(primaryReady.headers()["x-test-replica"]).toBe("replica-1");
  let key: string | undefined;
  let receipt: CommandReceipt | undefined;
  await page.route("**/api/incidents/HEALTHY/commands", async (route) => {
    key = route.request().headers()["idempotency-key"];
    const committed = await route.fetch();
    expect(committed.status()).toBe(200);
    receipt = await committed.json();
    process.kill(primary, "SIGTERM");
    await expect.poll(async () => {
      try { return (await page.request.get("http://127.0.0.1:8911/readyz", { timeout: 500 })).ok(); }
      catch { return false; }
    }).toBe(false);
    await route.abort("connectionreset");
  });
  await page.goto("/incidents/HEALTHY");
  const closure = await decisionForm(page, "Close verified incident", "Five covered healthy observations met the configured hold.");
  await closure.getByRole("button", { name: "Close verified incident", exact: true }).click();
  await expect(page.getByText("Resolved", { exact: true }).first()).toBeVisible();
  await expect.poll(async () => (await page.request.get("/api/readyz")).headers()["x-test-replica"]).toBe("replica-2");
  expect(key).toBeTruthy();
  expect(receipt).toBeTruthy();
  const reconciled = await page.request.get(`/api/incidents/HEALTHY/commands/${key}`);
  expect(reconciled.headers()["x-test-replica"]).toBe("replica-2");
  expect(await reconciled.json()).toMatchObject({ id: receipt!.id, sequence: receipt!.sequence });
  await page.reload();
  await expect(page.getByText("Resolved", { exact: true }).first()).toBeVisible();
  const m = await projection(page.request, "M");
  expect(m.verification.appliedRevision).toBe("7b3c41a");
  expect(m.verification.closureEligible).toBe(false);
});
