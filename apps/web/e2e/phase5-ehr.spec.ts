/**
 * Workflow E: a hybrid clinic connects a FHIR R4 EHR, imports a patient after review, and an approved
 * prescription syncs automatically.
 * Workflow F: the EHR goes down; signing still works; the sync is queued and retried, and after the outage
 * it succeeds exactly once.
 * The EHR is the fake FHIR server (synthetic data) started by the Playwright config on port 8095.
 */
import { expect, type APIRequestContext, type Page, test } from "@playwright/test";

import { registerAndSignIn } from "./helpers";

const FHIR = "http://127.0.0.1:8095";
const SIGNATURE = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==",
  "base64",
);

async function stats(request: APIRequestContext): Promise<{ documents: number; creates: number }> {
  return (await (await request.get(`${FHIR}/_drill/stats`)).json()) as { documents: number; creates: number };
}

async function signPrescription(page: Page, patientUrl: string): Promise<void> {
  await page.goto(patientUrl);
  await page.getByRole("button", { name: "New prescription" }).click();
  await expect(page.getByTestId("rx-editor")).toBeVisible();
  await page.getByLabel("Prescription dictation").fill("Prescribe Paracetamol 650 mg, one tablet twice daily after food for three days");
  await page.getByRole("button", { name: "Add to prescription" }).click();
  await page.getByTestId("rx-item").getByRole("button", { name: "Verify" }).click();
  await page.getByRole("button", { name: "Approve & sign" }).click();
  await page.getByRole("button", { name: "Sign prescription" }).click();
  await expect(page.getByTestId("rx-status")).toHaveText("signed");
}

test.afterEach(async ({ request }) => {
  await request.post(`${FHIR}/_drill/up`);
});

test("hybrid clinic connects a FHIR EHR, imports a patient and syncs exactly once through an outage", async ({ page, request }) => {
  await registerAndSignIn(page, request, "Dr Ishaan Kulkarni");

  // Hybrid mode and a prescribing profile
  await page.goto("/settings");
  await page.getByLabel("Operating mode").selectOption("hybrid");
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.getByRole("link", { name: "EHR Integrations" })).toBeVisible();
  await page.getByLabel("Medical registration number").fill("KMC-SYN-55501");
  await page.getByRole("button", { name: "Save registration number" }).click();
  await page.getByLabel("Signature image").setInputFiles({ name: "signature.png", mimeType: "image/png", buffer: SIGNATURE });
  await expect(page.getByRole("img", { name: "Your signature" })).toBeVisible();

  // Workflow E.1: create, test, discover capabilities, choose what to send
  await page.getByRole("link", { name: "EHR Integrations" }).click();
  await page.getByRole("link", { name: "New connection" }).click();
  await page.getByRole("textbox", { name: "Name", exact: true }).fill("City Hospital FHIR");
  await page.getByLabel("2. Address").fill(`${FHIR}/fhir`);
  await page.getByLabel("3. Authentication").selectOption("none");
  await page.getByRole("button", { name: "Save and continue" }).click();
  await expect(page.getByRole("heading", { name: "City Hospital FHIR" })).toBeVisible();
  await expect(page.getByTestId("connection-status")).toHaveText("Not tested");
  await page.getByRole("button", { name: "Test connection" }).click();
  await expect(page.getByTestId("test-result")).toContainText("Connected");
  await expect(page.getByTestId("connection-status")).toHaveText("Active");
  await expect(page.getByTestId("capabilities")).toContainText("Can import patients");
  await expect(page.getByTestId("capabilities")).toContainText("Can receive documents");
  await page.getByLabel("Prescriptions").selectOption("auto_on_approval");
  const saved = page.waitForResponse((r) => r.request().method() === "PATCH" && r.url().includes("/integrations/connections/"));
  await page.getByRole("button", { name: "Save sync policy" }).click();
  expect((await saved).status()).toBe(200);
  await expect(page.getByLabel("Prescriptions")).toHaveValue("auto_on_approval");

  // Workflow E.2: search from the patients page, review, and import only what is chosen
  await page.goto("/patients?q=Synthetic");
  await page.getByTestId("ehr-search-panel").getByRole("button", { name: /Search City Hospital FHIR/ }).click();
  await page.getByRole("button", { name: "Search EHR" }).click();
  const row = page.getByTestId("ehr-results").getByRole("row").filter({ hasText: "Meera" });
  await expect(row).toContainText("Not in this clinic");
  await row.getByRole("button", { name: "Review import" }).click();
  await expect(page.getByTestId("staged-review")).toContainText("It is not part of the clinical record until you choose");
  await page.getByLabel(/Penicillin/).check();
  await expect(page.getByLabel(/Type 2 diabetes mellitus/)).not.toBeChecked();
  await page.getByRole("button", { name: "Create new patient" }).click();
  await expect(page).toHaveURL(/\/patients\/[0-9a-f-]+$/);
  const patientUrl = page.url();
  await page.getByRole("tab", { name: "Allergies" }).click();
  await expect(page.getByText("Penicillin").first()).toBeVisible();

  // Workflow E.3: an approved prescription syncs automatically
  const before = await stats(request);
  await signPrescription(page, patientUrl);
  await expect(page.getByTestId("sync-badge")).toContainText("Synced to City Hospital FHIR", { timeout: 30_000 });
  expect((await stats(request)).documents).toBe(before.documents + 1);

  // Workflow F: the EHR goes down; clinical work continues; the sync is queued and retried
  await request.post(`${FHIR}/_drill/down`);
  await signPrescription(page, patientUrl);
  await expect(page.getByTestId("sync-badge")).toContainText("queued, retrying", { timeout: 30_000 });
  await page.goto("/integrations");
  await expect(page.getByTestId("integration-summary")).toContainText("Failed");
  await page.getByRole("tab", { name: "Sync jobs" }).click();
  const retrying = page.getByTestId("job-row").filter({ hasText: "Retrying" });
  await expect(retrying).toHaveCount(1);

  // The EHR is back: retry now (otherwise the backoff retries it within minutes)
  await request.post(`${FHIR}/_drill/up`);
  await retrying.getByRole("button", { name: "Details" }).click();
  await expect(page.getByTestId("job-detail")).toContainText("could not be reached");
  await page.getByRole("button", { name: "Retry now" }).click();
  await expect(page.getByTestId("job-detail")).toContainText("Synced", { timeout: 30_000 });
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("job-row").filter({ hasText: "Synced" })).toHaveCount(2);

  // Exactly once: two documents in the EHR, and nothing more after further polling
  expect((await stats(request)).documents).toBe(before.documents + 2);
  await page.waitForTimeout(3000);
  expect((await stats(request)).documents).toBe(before.documents + 2);

  // SMART App Launch: the EHR opens the app with patient context; the linked patient opens a consultation
  await page.goto("/integrations/new");
  await page.getByRole("textbox", { name: "Name", exact: true }).fill("City Hospital launch");
  await page.getByLabel("2. Address").fill(`${FHIR}/fhir`);
  await page.getByLabel("3. Authentication").selectOption("smart_app_launch");
  await page.getByLabel("Client ID").fill("copilot-e2e");
  await page.getByLabel(/Redirect URI/).fill("http://localhost:3010/smart/callback");
  await page.getByRole("button", { name: "Save and continue" }).click();
  await page.getByRole("button", { name: "Test connection" }).click();
  await expect(page.getByTestId("test-result")).toContainText("SMART App Launch is configured");
  await page.goto(`/smart/launch?iss=${encodeURIComponent(`${FHIR}/fhir`)}&launch=e2e-launch`);
  await expect(page).toHaveURL(/\/consultations\/[0-9a-f-]+$/, { timeout: 30_000 });
  await expect(page.getByText("Meera").first()).toBeVisible();
});
