/**
 * Workflow C: dictate a prescription → structured item → edit → verify → sign → PDF.
 * The ambiguous variant raises a clarification that blocks signing. Parsing runs on the development mock.
 */
import { expect, test } from "@playwright/test";

import { registerAndSignIn } from "./helpers";

// 1x1 PNG: a synthetic signature.
const SIGNATURE = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==",
  "base64",
);

test("doctor dictates, edits, verifies and signs a prescription; ambiguity blocks signing", async ({ page, request }) => {
  await registerAndSignIn(page, request, "Dr Arjun Rao");

  // Prescribing profile: registration number and signature
  await page.goto("/settings");
  await page.getByLabel("Medical registration number").fill("KMC-SYN-24680");
  await page.getByRole("button", { name: "Save registration number" }).click();
  await expect(page.getByText("Current: KMC-SYN-24680")).toBeVisible();
  await page.getByLabel("Signature image").setInputFiles({ name: "signature.png", mimeType: "image/png", buffer: SIGNATURE });
  await expect(page.getByRole("img", { name: "Your signature" })).toBeVisible();

  // Patient
  const family = `Kamath${Date.now() % 100000}`;
  await page.goto("/patients/new");
  await page.getByLabel("Given name").fill("Latha");
  await page.getByLabel("Family name").fill(family);
  await page.getByLabel("Date of birth").fill("1982-11-02");
  await page.getByRole("button", { name: "Register patient" }).click();
  await expect(page.getByRole("button", { name: "New prescription" })).toBeVisible();
  const patientUrl = page.url();

  // Dictate the spec example
  await page.getByRole("button", { name: "New prescription" }).click();
  await expect(page.getByTestId("rx-editor")).toBeVisible();
  await page.getByLabel("Prescription dictation").fill(
    "Prescribe Paracetamol 650 mg, one tablet twice daily after food for three days",
  );
  await page.getByRole("button", { name: "Add to prescription" }).click();
  const item = page.getByTestId("rx-item");
  await expect(item.getByTestId("rx-item-title")).toHaveText("paracetamol 650 mg tablet");
  await expect(item.getByTestId("rx-item-directions")).toHaveText("1 tablet · BD (twice daily) · after food · 3 days");
  await expect(item.getByTestId("rx-item-status")).toHaveText("Not verified");
  await expect(page.getByTestId("interaction-check")).toContainText("Interaction check unavailable");
  await expect(page.getByRole("button", { name: "Approve & sign" })).toBeDisabled();

  // Edit the duration, then verify and sign
  await item.getByRole("button", { name: "Edit" }).click();
  await item.getByLabel("Duration", { exact: true }).fill("5");
  await item.getByRole("button", { name: "Save item" }).click();
  await expect(item.getByTestId("rx-item-directions")).toContainText("5 days");
  await expect(item).toContainText("Qty 10");
  await item.getByRole("button", { name: "Verify" }).click();
  await expect(item.getByTestId("rx-item-status")).toHaveText("Verified");
  await expect(page.getByText("Everything is verified. Ready to sign.")).toBeVisible();
  await page.getByRole("button", { name: "Approve & sign" }).click();
  await expect(page.getByText("The dictation was parsed by a development mock, not real AI.")).toBeVisible();
  await page.getByRole("button", { name: "Sign prescription" }).click();
  await expect(page.getByTestId("rx-status")).toHaveText("signed");

  const downloadPromise = page.waitForEvent("download");
  await page.getByRole("button", { name: "PDF", exact: true }).click();
  expect((await downloadPromise).suggestedFilename()).toMatch(/^prescription-v\d+\.pdf$/);

  // Recorded on the patient: medication list and documents
  await page.goto(patientUrl);
  await page.getByRole("tab", { name: "Medications" }).click();
  await expect(page.getByText(/paracetamol 650 mg/i).first()).toBeVisible();
  await page.getByRole("tab", { name: "Documents" }).click();
  await expect(page.getByText(/Prescription/).first()).toBeVisible();

  // History Q&A: cited answers from this patient's records; absent data is "not found"
  await page.getByRole("tab", { name: "History", exact: true }).click();
  await page.getByRole("button", { name: "What medications is this patient currently taking?" }).click();
  const answer = page.getByTestId("history-answer");
  await expect(answer).toContainText(/paracetamol 650 mg/i);
  await expect(answer.getByRole("link").first()).toBeVisible(); // each statement cites a record
  await page.getByLabel("Question about the patient's records").fill("What did the MRI show?");
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  await expect(answer).toContainText("Not found in this patient's records.");

  // Ambiguous variant: a question blocks signing
  await page.getByRole("button", { name: "New prescription" }).click();
  await page.getByLabel("Prescription dictation").fill("Paracetamol twice daily");
  await page.getByRole("button", { name: "Add to prescription" }).click();
  await expect(page.getByTestId("rx-item-status")).toHaveText("Needs your answer");
  await expect(page.getByTestId("rx-clarification").first()).toContainText("No strength was dictated");
  await expect(page.getByLabel("Before signing")).toContainText("question(s) to answer");
  await expect(page.getByRole("button", { name: "Approve & sign" })).toBeDisabled();
  await expect(page.getByRole("button", { name: "Verify" })).toBeDisabled();
});
