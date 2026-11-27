import { expect, type APIRequestContext, type Page } from "@playwright/test";

export const MAILPIT = process.env.MAILPIT_URL ?? "http://127.0.0.1:8035";
export const PASSWORD = "Correct-Horse-Battery-42";

export async function tokenFromMailpit(request: APIRequestContext, to: string): Promise<string> {
  for (let attempt = 0; attempt < 30; attempt++) {
    const search = await request.get(`${MAILPIT}/api/v1/search`, { params: { query: `to:"${to}"` } });
    const { messages } = (await search.json()) as { messages: { ID: string }[] };
    const first = messages[0];
    if (first) {
      const msg = (await (await request.get(`${MAILPIT}/api/v1/message/${first.ID}`)).json()) as { Text: string };
      const match = /token=([A-Za-z0-9_-]+)/.exec(msg.Text);
      if (match?.[1]) return match[1];
    }
    await new Promise((r) => setTimeout(r, 500));
  }
  throw new Error(`No email for ${to}`);
}

/** Registers a new doctor (synthetic), verifies via Mailpit and signs in. Returns the email. */
export async function registerAndSignIn(page: Page, request: APIRequestContext, fullName = "Dr Kavya Hegde") {
  const email = `e2e.${Date.now()}.${Math.floor(Math.random() * 1e6)}@example.com`;
  const res = await request.post("/api/v1/auth/register", {
    data: { full_name: fullName, email, password: PASSWORD, organization_name: "E2E Clinic" },
  });
  expect(res.status()).toBe(202);
  const token = await tokenFromMailpit(request, email);
  expect((await request.post("/api/v1/auth/verify-email", { data: { token } })).status()).toBe(200);
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: `Welcome, ${fullName}` })).toBeVisible();
  return email;
}
