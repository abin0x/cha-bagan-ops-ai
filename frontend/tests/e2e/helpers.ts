import { expect, type APIRequestContext, type Browser, type Page } from "@playwright/test";

export const API = "http://127.0.0.1:8000";
export type Role = "sre" | "platform" | "owner" | "manager";

export async function resetStub(request: APIRequestContext) {
  const r = await request.post(`${API}/__reset`);
  expect(r.ok(), "dev API stub must run with DEV_API_ALLOW_RESET=1").toBeTruthy();
}

export async function signIn(page: Page, role: Role) {
  await page.goto("/incidents");
  await page.getByTestId(`start-${role}`).click();
  await expect(page.getByTestId("incident-queue")).toBeVisible();
}

export async function newSession(browser: Browser, role: Role) {
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const page = await ctx.newPage();
  await signIn(page, role);
  return { ctx, page };
}

/** Raw command through the same-origin /api prefix, with the page's cookies and CSRF token. */
/** Raw write through the same-origin /api prefix (suggested API routes), with the page's cookies and CSRF token. */
export async function rawCommand(page: Page, path: string, body: unknown, key: string, method: "POST" | "PATCH" | "PUT" = "POST") {
  return page.evaluate(
    async ({ path, body, key, method }) => {
      const csrf = decodeURIComponent(document.cookie.match(/(?:^|;\s*)cb_csrf=([^;]+)/)?.[1] ?? "");
      const res = await fetch(`/api${path}`, {
        method,
        headers: { "content-type": "application/json", "idempotency-key": key, "x-csrf-token": csrf },
        body: JSON.stringify(body),
      });
      return { status: res.status, body: await res.json() };
    },
    { path, body, key, method },
  );
}

export async function readIncident(page: Page, id: string) {
  return page.evaluate(async (id) => (await fetch(`/api/incidents/${id}`)).json(), id);
}

export function measureRow(page: Page, key: string) {
  return page.getByTestId("impact-measures").locator(`tr[data-measure="${key}"]`);
}
