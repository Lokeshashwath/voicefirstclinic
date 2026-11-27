/**
 * Phase 1 exit criterion: register → verify (via Mailpit) → login → add patient →
 * duplicate warning → profile → dashboard count. Synthetic data only.
 */
import { expect, type APIRequestContext, type Page, test } from "@playwright/test";

const MAILPIT = process.env.MAILPIT_URL ?? "http://127.0.0.1:8035";
const PASSWORD = "Correct-Horse-Battery-42";

async function tokenFromMailpit(request: APIRequestContext, to: string): Promise<string> {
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
  throw new Error(`No verification email for ${to}`);
}

async function fillPatient(page: Page, p: { given: string; family: string; dob: string; phone: string }) {
  await page.getByLabel("Given name").fill(p.given);
  await page.getByLabel("Family name").fill(p.family);
  await page.getByLabel("Date of birth").fill(p.dob);
  await page.getByLabel("Gender").selectOption("female");
  await page.getByLabel("Phone", { exact: true }).fill(p.phone);
}

test("doctor registers, verifies email, signs in and registers a patient", async ({ page, request }) => {
  const email = `e2e.${Date.now()}@example.com`;
  const patient = { given: "Shwetha", family: `Gowda${Date.now() % 100000}`, dob: "1988-03-14", phone: "+91 98450 77777" };

  // Register
  await page.goto("/register");
  await page.getByLabel("Full name").fill("Dr Ananya Rao");
  await page.getByLabel("Work email").fill(email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByLabel("Clinic or practice name").fill("Rao Family Clinic");
  await page.getByLabel("Type").selectOption("clinic");
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByText("Check your email")).toBeVisible();

  // Sign-in is refused until the email is verified
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByText(/verify your email/i)).toBeVisible();

  // Verify via the link emailed to Mailpit
  const token = await tokenFromMailpit(request, email);
  await page.goto(`/verify-email?token=${token}`);
  await expect(page.getByText("Email verified. You can now sign in.")).toBeVisible();

  // Sign in
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Welcome, Dr Ananya Rao" })).toBeVisible();
  await expect(page.getByText(/NOT REAL AI/)).toBeVisible(); // mock providers are clearly labelled
  await expect(page.getByText("Standalone", { exact: true })).toBeVisible();

  // Register a patient
  await page.getByRole("link", { name: "New patient" }).click();
  await fillPatient(page, patient);
  await page.getByLabel("Preferred language").selectOption("kn");
  await page.getByRole("button", { name: "Register patient" }).click();
  await expect(page.getByRole("heading", { name: `${patient.given} ${patient.family}` })).toBeVisible();
  await expect(page.getByText(/^P\d{6}$/)).toBeVisible();
  await expect(page.getByText("No allergies recorded")).toBeVisible();

  // Record an allergy: it is pinned in the patient header
  await page.getByRole("tab", { name: "Allergies" }).click();
  await page.getByLabel("Substance").fill("Penicillin");
  await page.getByLabel("Severity").selectOption("severe");
  await page.getByRole("button", { name: "Add allergy" }).click();
  await expect(page.getByLabel("Allergies").getByText("Penicillin (severe)")).toBeVisible();

  // Same person again: live duplicate warning, and the server refuses without confirmation
  await page.goto("/patients/new");
  await fillPatient(page, patient);
  await expect(page.getByTestId("duplicate-warning")).toContainText("This patient may already be registered");
  await page.getByRole("button", { name: "Register patient" }).click();
  await expect(page.getByRole("button", { name: /different person/ })).toBeVisible();

  // Dashboard shows the single registered patient
  await page.getByRole("link", { name: "Dashboard" }).click();
  const total = page.locator("[data-slot=card]", { hasText: "Total patients" });
  await expect(total).toContainText("1");

  // Search finds the patient by MRN-less name query
  await page.getByLabel("Search patients by name, MRN or phone").fill(patient.family);
  await page.keyboard.press("Enter");
  await expect(page.getByRole("link", { name: `${patient.given} ${patient.family}` })).toBeVisible();
});
