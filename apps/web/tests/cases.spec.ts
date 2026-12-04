import { expect, test } from "@playwright/test";

test("team health evidence deep links retain the dependency and its recorded scope", async ({ page }) => {
  await page.goto("/platform-health?mode=fixture");
  await expect(page.getByRole("heading", { name: "AI model unavailable" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Alert transitions" })).toBeVisible();
  await expect(page.getByRole("row", { name: /worker stall and queue age/i })).toContainText("Cleared");
  const evidence = page.getByRole("link", { name: "Inspect AI model gateway evidence" });
  await evidence.focus();
  await page.keyboard.press("Enter");
  const dialog = page.getByRole("dialog");
  await expect(dialog).toContainText("inference_probe_status = timeout");
  await expect(dialog).toContainText("Team-generated commander health snapshot");
  await expect(dialog.getByRole("button", { name: "Close source record" })).toBeFocused();
  await page.reload();
  await expect(dialog).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  await expect(page).toHaveURL(/\/platform-health\?mode=fixture$/);
});

test("H keeps human closure held through a sample gap and records one terminal escalation", async ({ page }) => {
  await page.goto("/incidents/H?mode=fixture");
  const verification = page.getByRole("region", { name: "Recovery verification" });
  await expect(verification).toContainText("A missing interval breaks the configured hold.");
  await expect(verification.getByRole("list", { name: "Hold coverage by sample time" }).getByText("Gap", { exact: true })).toHaveCount(1);
  await expect(verification.getByText("Held", { exact: true })).toBeVisible();
  const timeline = page.getByRole("region", { name: "Durable incident history" });
  await expect(timeline.getByText("Terminal recovery escalation", { exact: true })).toHaveCount(1);
});

test("F and G expose the exact approval and controller ownership boundaries", async ({ page }) => {
  await page.goto("/incidents/F?mode=fixture");
  const decision = page.getByRole("complementary", { name: "Current decision" });
  await expect(decision.getByText("Human recency held this action", { exact: true })).toBeVisible();
  await expect(decision.getByText("Rafi Ahmed changed the target 22 minutes ago. An automatic revert is held.", { exact: true }).filter({ visible: true })).toBeVisible();
  await decision.getByText("Exact arguments, risk and approval", { exact: true }).click();
  await expect(decision.getByText("Required", { exact: true })).toBeVisible();

  await page.goto("/incidents/G?mode=fixture");
  await expect(page.getByText("Self-heal ownership held this action", { exact: true })).toBeVisible();
  const timeline = page.getByRole("region", { name: "Durable incident history" });
  await expect(timeline.getByText("Direct write refused", { exact: true })).toBeVisible();
  await expect(timeline.getByText("Terminal controller conflict escalated", { exact: true })).toHaveCount(1);
  await expect(page.getByRole("heading", { name: "Resume planning" })).toBeVisible();
});

test("C, D and E retain their measured traffic and replica scope", async ({ page }) => {
  await page.goto("/incidents/C?mode=fixture");
  const impact = page.getByRole("region", { name: "Customer impact" });
  await expect(impact).toContainText("9,000 of 30,000 requests were locally shed at the edge");
  const adjusted = impact.getByRole("row", { name: /Stable eligible failures/ });
  await expect(adjusted).toContainText("420 / 21,000");
  await expect(adjusted).toContainText("2%");

  await page.goto("/incidents/D?mode=fixture");
  await expect(impact.getByRole("row", { name: /Logical payment requests/ })).toContainText("4%");
  await expect(impact.getByRole("row", { name: /All payment attempts/ })).toContainText("11.11");
  await expect(impact).toContainText("1.08×");

  await page.goto("/incidents/E?mode=fixture");
  await expect(impact).toContainText("One of six checkout replicas");
  await expect(page.getByText("SEV-2", { exact: true })).toBeVisible();
});

test("I through L render distinct causes through the same findings workspace", async ({ page }) => {
  const diagnosis = page.getByRole("region", { name: "Diagnosis and evidence" });
  await page.goto("/incidents/I?mode=fixture");
  await expect(diagnosis.getByRole("heading", { name: "New checkout timeout" })).toBeVisible();
  await expect(diagnosis.getByRole("heading", { name: "Processor capacity saturation" })).toBeVisible();
  await page.goto("/incidents/J?mode=fixture");
  await expect(diagnosis.getByRole("heading", { name: "Earlier destination binding update" })).toBeVisible();
  await expect(diagnosis.getByRole("heading", { name: "Newer logging revision" })).toBeVisible();
  await page.goto("/incidents/K?mode=fixture&evidence=k-diff");
  await expect(page.getByRole("dialog")).toContainText('flag_audit event_id="FLAG-782"');
  await page.goto("/incidents/L?mode=fixture&evidence=l-edge");
  await expect(page.getByRole("dialog")).toContainText("1,391 acquisition timeouts");
});

test("N, O, P and R retain route, alert, evidence-gap and guard scope", async ({ page }) => {
  await page.goto("/incidents/N?mode=fixture");
  const impact = page.getByRole("region", { name: "Customer impact" });
  await expect(impact).toContainText("Availability met its objective");
  await impact.getByRole("link", { name: "/v1/payments/capture" }).click();
  await expect(page).toHaveURL(/scope=%2Fv1%2Fpayments%2Fcapture/);
  await page.goto("/incidents/O?mode=fixture");
  await page.getByText(/All scoped evidence/).click();
  await expect(page.getByRole("link", { name: /^Original alert O-/ })).toHaveCount(15);
  await page.getByRole("link", { name: "Original alert O-15" }).click();
  await expect(page.getByRole("dialog")).toContainText("directory=case-o-22");
  await page.goto("/incidents/P?mode=fixture");
  await expect(page.getByText(/cohort-to-upstream mappings.*14:37 and 14:42 BDT/)).toBeVisible();
  await page.goto("/incidents/R?mode=fixture");
  await expect(page.getByText("Idempotency held this action", { exact: true })).toBeVisible();
  await expect(page.getByRole("region", { name: "Durable incident history" }).getByText("Original effect recorded", { exact: true })).toHaveCount(1);
  await expect(page.getByText("Repeat effect rejected", { exact: true }).filter({ visible: true })).toBeVisible();
});
