/**
 * Workflow B (standalone medical scribe): consultation -> consent -> capture -> AI draft -> edit ->
 * approve -> PDF, with no EHR. The LLM is the development mock (copies patient speech verbatim).
 */
import { expect, test } from "@playwright/test";

import { registerAndSignIn } from "./helpers";

test("doctor records a consultation, edits and approves the AI-drafted note, and exports the PDF", async ({ page, request }) => {
  await registerAndSignIn(page, request, "Dr Meera Shetty");

  // Patient
  await page.goto("/patients/new");
  await page.getByLabel("Given name").fill("Kiran");
  await page.getByLabel("Family name").fill(`Naik${Date.now() % 100000}`);
  await page.getByLabel("Date of birth").fill("1979-07-21");
  await page.getByRole("button", { name: "Register patient" }).click();
  await expect(page.getByRole("button", { name: "Start conversation" })).toBeVisible();

  // Consultation (same language: scribe only)
  await page.getByRole("button", { name: "Start conversation" }).click();
  await expect(page.getByRole("radio", { name: /Record only/ })).toBeChecked(); // same language: the default
  await page.getByRole("button", { name: "Continue: record only" }).click();
  await expect(page.getByText("Patient consent")).toBeVisible();
  await page.getByRole("button", { name: "Patient agrees" }).click();
  await page.getByRole("button", { name: "Start conversation" }).click();
  await expect(page.getByTestId("consultation-status")).toHaveText("in progress");
  // Same language: recorded for the note, nothing translated, so no patient view or read-aloud
  await expect(page.getByTestId("record-only")).toHaveText(/Record only · no translation/);
  await expect(page.getByRole("button", { name: /Patient view/ })).toHaveCount(0);
  await expect(page.getByRole("button", { name: /Speaking aloud/ })).toHaveCount(0);

  // Patient speaks through the (fake) microphone; doctor adds a typed observation
  const patientButton = page.getByRole("button", { name: /Patient speaking/ });
  await expect(patientButton).toBeEnabled();
  await patientButton.click();
  // Wait until the recorder has run for 2 s (a fixed sleep raced the microphone start under load).
  await expect(page.getByRole("status").filter({ hasText: /REC 00:0[2-9]/ })).toBeVisible({ timeout: 15_000 });
  await page.getByRole("button", { name: /Stop & translate/ }).click();
  await expect(page.getByTestId("turn-patient").getByTestId("original-text")).toContainText("[MOCK ASR en]");
  await page.getByLabel("Typed message from").selectOption("doctor");
  await page.getByLabel("Type a message to translate").fill("Temperature is 101 F, throat is red.");
  await page.getByRole("button", { name: "Add" }).click();
  await expect(page.getByTestId("turn-doctor")).toContainText("Temperature is 101 F");

  // Stop: the note is drafted from the transcript
  await page.getByRole("button", { name: "Finish & draft records" }).click();
  const editor = page.getByTestId("note-editor");
  await expect(editor.getByTestId("note-status")).toHaveText("draft", { timeout: 30_000 });
  await expect(editor.getByText("AI: development mock")).toBeVisible();
  const hpi = editor.getByTestId("section-history_of_present_illness");
  await expect(hpi).toContainText("[MOCK] [MOCK ASR en]");
  await expect(hpi).toContainText("Patient-reported");
  await expect(editor.getByTestId("section-diagnosis")).toContainText("Not documented");

  // Clicking an item highlights where it was said
  await hpi.getByRole("button", { name: /\[MOCK\]/ }).click();
  await expect(page.locator("[data-highlighted]")).toHaveCount(1);

  // The doctor documents the diagnosis themselves and saves
  const diagnosis = editor.getByTestId("section-diagnosis");
  await diagnosis.getByRole("button", { name: "Add" }).click();
  await diagnosis.getByLabel("Item text").fill("Acute pharyngitis");
  await diagnosis.getByRole("button", { name: "Done" }).click();
  await expect(editor.getByRole("button", { name: "Approve" })).toBeDisabled(); // unsaved changes
  await editor.getByRole("button", { name: "Save draft" }).click();
  await expect(editor.getByRole("button", { name: "Saved" })).toBeVisible();
  await expect(diagnosis).toContainText("Doctor-confirmed");

  // Approve exactly this version
  await editor.getByRole("button", { name: "Approve" }).click();
  await expect(page.getByText("This draft was produced by a development mock, not real AI.")).toBeVisible();
  await page.getByRole("button", { name: "Approve note" }).click();
  await expect(editor.getByTestId("note-status")).toHaveText("approved");
  await expect(editor.getByRole("button", { name: "Amend" })).toBeVisible();

  // Final PDF
  const downloadPromise = page.waitForEvent("download");
  await editor.getByRole("button", { name: "PDF" }).click();
  const download = await downloadPromise;
  expect(download.suggestedFilename()).toMatch(/^consultation-note-v\d+\.pdf$/);

  // It is filed under the patient's documents
  await page.getByRole("link", { name: /Kiran Naik/ }).click();
  await page.getByRole("tab", { name: "Documents" }).click();
  await expect(page.getByText(/Consultation note/).first()).toBeVisible();
  await page.getByRole("tab", { name: "Consultations" }).click();
  await expect(page.getByRole("cell", { name: "completed" })).toBeVisible();
});
