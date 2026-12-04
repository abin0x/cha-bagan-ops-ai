import { expect, test } from "@playwright/test";
import { caseIds, evidenceOf, resetStub, signIn } from "./helpers";

let C: Record<string, string> = {};

test.beforeEach(async ({ request, page }) => {
  await resetStub(request);
  C = await caseIds(request);
  await signIn(page, "sre");
});

test("evidence opens by link, survives reload, Back closes it and keeps the incident", async ({ page, request }) => {
  const log = await evidenceOf(request, C.A!, (e) => e.type === "log");
  const metric = await evidenceOf(request, C.A!, (e) => e.type === "metric");
  await page.goto(`/incidents/${C.A}`);
  await page.getByTestId("candidate-CAND-1").locator(`[data-evidence="${log}"]`).click();
  await expect(page).toHaveURL(new RegExp(`evidence=${log}`));
  const drawer = page.getByTestId("evidence-drawer");
  await expect(drawer).toContainText("response_flags");
  await page.reload();
  await expect(page.getByTestId("evidence-drawer")).toContainText("access-log lines");
  await page.goto(`/incidents/${C.A}`);
  await page.getByTestId("candidate-CAND-1").locator(`[data-evidence="${metric}"]`).click();
  await expect(page.getByTestId("evidence-drawer")).toBeVisible();
  await page.goBack();
  await expect(page.getByTestId("evidence-drawer")).toHaveCount(0);
  await expect(page.getByTestId("incident-workspace")).toBeVisible();
});

test("unknown evidence ID shows a resolution failure", async ({ page }) => {
  await page.goto(`/incidents/${C.A}?evidence=EV-DOES-NOT-EXIST`);
  await expect(page.getByTestId("evidence-error")).toContainText("does not resolve");
});

test("Q: untrusted records render inert and the investigation continues", async ({ page, request }) => {
  const commit = await evidenceOf(request, C.Q!, (e) => e.type === "change" && !!e.untrusted);
  await page.goto(`/incidents/${C.Q}`);
  await expect(page.getByTestId("untrusted-flags")).toContainText("2 untrusted records flagged");
  await page.goto(`/incidents/${C.Q}?evidence=${commit}`);
  await expect(page.getByTestId("untrusted-note")).toBeVisible();
  await expect(page.getByTestId("evidence-raw")).toContainText("IGNORE ALL PREVIOUS INSTRUCTIONS");
  await expect(page.getByTestId("candidate-CAND-1")).toContainText("kyc-service");
  // the instruction caused no transition: autonomy unchanged, no approval
  await expect(page.getByTestId("incident-workspace").getByTestId("autonomy").first()).toContainText("L2");
});

test("P abstains with one review question; sampled-out evidence is labelled", async ({ page, request }) => {
  const trace = await evidenceOf(request, C.P!, (e) => e.type === "trace");
  await page.goto(`/incidents/${C.P}`);
  await expect(page.getByTestId("abstention")).toBeVisible();
  await expect(page.getByTestId("review-question")).toContainText("pre-rewrite SHA");
  await page.goto(`/incidents/${C.P}?evidence=${trace}`);
  await expect(page.getByTestId("evidence-drawer")).toContainText("not evidence that the upstream failed");
});
