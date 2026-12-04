import { expect, test } from "@playwright/test";
import { resetStub, signIn } from "./helpers";

test.beforeEach(async ({ request, page }) => {
  await resetStub(request);
  await signIn(page, "sre");
});

test("evidence opens by link, survives reload, Back closes it and keeps the incident", async ({ page }) => {
  await page.goto("/incidents/INC-2042");
  await page.getByTestId("candidate-CAND-1").locator('[data-evidence="EV-INC-2042-02"]').click();
  await expect(page).toHaveURL(/evidence=EV-INC-2042-02/);
  const drawer = page.getByTestId("evidence-drawer");
  await expect(drawer).toContainText("response_flags");
  await page.reload();
  await expect(page.getByTestId("evidence-drawer")).toContainText("4,251 access-log lines");
  await page.goto("/incidents/INC-2042");
  await page.getByTestId("candidate-CAND-1").locator('[data-evidence="EV-INC-2042-01"]').click();
  await expect(page.getByTestId("evidence-drawer")).toBeVisible();
  await page.goBack();
  await expect(page.getByTestId("evidence-drawer")).toHaveCount(0);
  await expect(page.getByTestId("incident-workspace")).toBeVisible();
});

test("unknown evidence ID shows a resolution failure", async ({ page }) => {
  await page.goto("/incidents/INC-2042?evidence=EV-INC-2042-99");
  await expect(page.getByTestId("evidence-error")).toContainText("does not resolve");
});

test("Q: untrusted records render inert and the investigation continues", async ({ page }) => {
  await page.goto("/incidents/INC-2047");
  await expect(page.getByTestId("untrusted-flags")).toContainText("2 untrusted records flagged");
  await page.goto("/incidents/INC-2047?evidence=EV-INC-2047-01");
  await expect(page.getByTestId("untrusted-note")).toBeVisible();
  await expect(page.getByTestId("evidence-raw")).toContainText("IGNORE ALL PREVIOUS INSTRUCTIONS");
  await expect(page.getByTestId("candidate-CAND-1")).toContainText("kyc-service");
  // the instruction caused no transition: autonomy unchanged, no approval
  await expect(page.getByTestId("incident-workspace").getByTestId("autonomy").first()).toContainText("L2");
});

test("P abstains with one review question; sampled-out evidence is labelled", async ({ page }) => {
  await page.goto("/incidents/INC-2046");
  await expect(page.getByTestId("abstention")).toBeVisible();
  await expect(page.getByTestId("review-question")).toContainText("pre-rewrite SHA");
  await page.goto("/incidents/INC-2046?evidence=EV-INC-2046-02");
  await expect(page.getByTestId("evidence-drawer")).toContainText("not evidence that the upstream failed");
});
