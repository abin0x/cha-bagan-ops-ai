import { expect, test } from "@playwright/test";
import { rawCommand, resetStub, signIn } from "./helpers";

test.beforeEach(async ({ request, page }) => {
  await resetStub(request);
  await signIn(page, "platform");
});

test("healthy vs M comparison aligned at applied revision; only healthy is closure-eligible", async ({ page }) => {
  await page.goto("/replays");
  await page.getByTestId("compare-healthy-m").click();
  await expect(page.getByTestId("aligned-table")).toBeVisible();
  await expect(page.getByTestId("verdict-left")).toContainText("Closed by Nusrat Jahan");
  await expect(page.getByTestId("verdict-right")).toContainText("Not eligible");
  await expect(page.getByTestId("verdict-right")).toContainText("Shed load");
  await expect(page.getByTestId("aligned-table")).toContainText("gap (no sample)");
});

test("compare explains missing alignment when a run has no applied revision", async ({ page }) => {
  await page.goto("/replays/compare?left=team-healthy-s7&right=team-p-s1080");
  await expect(page.getByTestId("alignment-unavailable")).toBeVisible();
});

test("replay is read-only: no commands rendered, scrubber reads only, forced mutation refused", async ({ page }) => {
  const commands: string[] = [];
  page.on("request", (r) => {
    if (r.method() === "POST") commands.push(r.url());
  });
  await page.goto("/replays/team-a-s1065");
  await expect(page.getByText("Historical replay · read-only")).toBeVisible();
  await expect(page.getByTestId("approve-revision")).toHaveCount(0);
  await page.getByRole("button", { name: "Start" }).click();
  await expect(page).toHaveURL(/step=1/);
  await page.getByRole("button", { name: "Next event →" }).click();
  await expect(page).toHaveURL(/step=2/);
  await page.goBack();
  expect(commands).toEqual([]);
  const r = await rawCommand(page, "/replays/team-a-s1065/approvals", { decision: "approve", rationale: "forced" }, "replay-force-01");
  expect(r.status).toBe(409);
});

test("official runs are blocked without the official distribution", async ({ page }) => {
  await page.goto("/replays");
  await expect(page.getByTestId("runs-official").locator('tr[data-status="blocked"]')).toHaveCount(18);
  await page.goto("/replays/official-a");
  await expect(page.getByTestId("run-blocked")).toContainText("not supplied");
});
