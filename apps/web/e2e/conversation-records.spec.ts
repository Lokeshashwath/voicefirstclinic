/**
 * From the patient's page: a conversation is saved in the record; when it ends, the AI drafts the clinical note
 * and a prescription from the doctor's words, and both stay drafts until the doctor approves them.
 * AI providers are the development mocks. Synthetic data only.
 */
import { expect, test } from "@playwright/test";

import { registerAndSignIn } from "./helpers";

test("conversation from the patient page drafts the note and the prescription for approval", async ({ page, request }) => {
  await registerAndSignIn(page, request, "Dr Meera Joshi");
  await page.goto("/patients/new");
  await page.getByLabel("Given name").fill("Sunita");
  await page.getByLabel("Family name").fill(`Rao${Date.now() % 100000}`);
  await page.getByLabel("Date of birth").fill("1971-03-14");
  await page.getByRole("button", { name: "Register patient" }).click();

  await page.getByRole("button", { name: "Start conversation" }).click();
  await page.getByText("Translate live", { exact: true }).click();
  await page.getByLabel("Patient speaks").selectOption("kn");
  await expect(page.getByLabel(/Detect the patient's language automatically/)).toBeChecked();
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByRole("button", { name: "Patient agrees" }).click();
  await page.getByRole("button", { name: "Start conversation" }).click();
  await expect(page.getByTestId("consultation-status")).toHaveText("in progress");

  // Typed turns; the speaker comes from the language ("Auto (by language)" is the default)
  const box = page.getByLabel("Type a message to translate");
  await box.fill("ನನಗೆ ಜ್ವರ ಇದೆ");
  await page.getByRole("button", { name: "Translate" }).click();
  await expect(page.getByTestId("turn-patient").getByTestId("translated-text")).toHaveText("I have a fever");
  await box.fill("Take paracetamol 650 mg tablet twice daily for 3 days");
  await page.getByRole("button", { name: "Translate" }).click();
  await expect(page.getByTestId("turn-doctor")).toContainText("Take paracetamol 650 mg");

  await page.getByRole("button", { name: "Finish & draft records" }).click();
  const editor = page.getByTestId("note-editor");
  await expect(editor.getByTestId("note-status")).toHaveText("draft", { timeout: 30_000 });

  await page.getByRole("tab", { name: "Prescription" }).click();
  await expect(page.getByText(/AI draft from the doctor's words/)).toBeVisible({ timeout: 30_000 });
  await expect(page.getByTestId("rx-status")).toHaveText("draft");
  await expect(page.getByText(/paracetamol/i).first()).toBeVisible();
});
