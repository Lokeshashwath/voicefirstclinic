/**
 * Workflow D: inpatient admission → discharge instructions → AI draft from cited sources → edit →
 * record discharge → approve → PDF. The draft runs on the development mock.
 */
import { expect, test } from "@playwright/test";

import { registerAndSignIn } from "./helpers";

const SIGNATURE = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==",
  "base64",
);

test("doctor drafts, edits and approves a discharge summary from the admission record", async ({ page, request }) => {
  await registerAndSignIn(page, request, "Dr Kavya Hegde");
  await page.goto("/settings");
  await page.getByLabel("Medical registration number").fill("KMC-SYN-13579");
  await page.getByRole("button", { name: "Save registration number" }).click();
  await page.getByLabel("Signature image").setInputFiles({ name: "signature.png", mimeType: "image/png", buffer: SIGNATURE });
  await expect(page.getByRole("img", { name: "Your signature" })).toBeVisible();

  // Patient and admission
  await page.goto("/patients/new");
  await page.getByLabel("Given name").fill("Suresh");
  await page.getByLabel("Family name").fill(`Bhat${Date.now() % 100000}`);
  await page.getByLabel("Date of birth").fill("1968-05-09");
  await page.getByRole("button", { name: "Register patient" }).click();
  await expect(page.getByRole("tab", { name: "Admissions" })).toBeVisible();
  const patientUrl = page.url();
  await page.getByRole("tab", { name: "Admissions" }).click();
  await page.getByRole("button", { name: "Admit patient" }).click();
  await page.getByLabel("Ward / bed").fill("Ward 2, Bed 7");
  await page.getByLabel("Reason for admission").fill("High fever with vomiting");
  await page.getByLabel("Admission diagnosis").fill("Acute gastroenteritis");
  await page.getByRole("button", { name: "Admit", exact: true }).click();
  await expect(page.getByTestId("admission")).toContainText("Ward 2, Bed 7");

  // Discharge summary: instructions, then the draft
  await page.getByRole("button", { name: "Start discharge summary" }).click();
  await expect(page.getByTestId("discharge-editor")).toBeVisible();
  await expect(page.getByTestId("ds-section-2")).toContainText("Ward 2, Bed 7"); // from the record
  await page.getByLabel("Discharge instructions").fill(
    "Fever settled on the third day and oral intake improved. Follow up in OPD after one week.",
  );
  await page.getByRole("button", { name: "Add instructions" }).click();
  await expect(page.getByLabel("Dictated instructions")).toContainText("Fever settled");
  await page.getByRole("button", { name: "Draft summary" }).click();
  await expect(page.getByTestId("ds-section-6")).toContainText("Acute gastroenteritis", { timeout: 30_000 });
  await expect(page.getByTestId("ds-section-9")).toContainText("Fever settled on the third day");
  await expect(page.getByTestId("ds-section-12")).toContainText("Follow up in OPD after one week");
  await expect(page.getByTestId("ds-section-7")).toContainText("Not documented"); // nothing invented
  await expect(page.getByTestId("ds-section-3")).toContainText("Not documented"); // no discharge yet

  // Edit the hospital course
  const course = page.getByTestId("ds-section-9");
  await course.getByRole("button", { name: "Edit Hospital course item" }).first().click();
  await course.getByLabel("Item text").fill("Afebrile from day 3; tolerating oral diet.");
  await course.getByRole("button", { name: "Done" }).click();
  await expect(course).toContainText("Afebrile from day 3; tolerating oral diet.");
  await expect(course).toContainText("Edited");

  // Approval needs the discharge recorded on the admission
  await expect(page.getByLabel("Before approving")).toContainText("Record the discharge");
  await expect(page.getByRole("button", { name: "Approve & sign" })).toBeDisabled();
  const summaryUrl = page.url();
  await page.goto(patientUrl);
  await page.getByRole("tab", { name: "Admissions" }).click();
  await page.getByRole("button", { name: "Record discharge" }).click();
  await page.getByLabel("Condition at discharge").fill("Stable, afebrile");
  await page.getByRole("button", { name: "Save discharge" }).click();
  await expect(page.getByTestId("admission")).toContainText("Stable, afebrile");

  await page.goto(summaryUrl);
  await expect(page.getByTestId("ds-section-3")).toContainText("Discharged:");
  await expect(page.getByTestId("ds-section-10")).toContainText("Stable, afebrile");
  await expect(page.getByText("Ready to approve.")).toBeVisible();
  await page.getByRole("button", { name: "Approve & sign" }).click();
  await expect(page.getByText("This draft was produced by a development mock, not real AI.")).toBeVisible();
  await page.getByRole("button", { name: "Approve summary" }).click();
  await expect(page.getByTestId("discharge-status")).toHaveText("approved");
  await expect(page.getByTestId("ds-section-13")).toContainText("KMC-SYN-13579");

  const downloadPromise = page.waitForEvent("download");
  await page.getByRole("button", { name: "PDF", exact: true }).click();
  expect((await downloadPromise).suggestedFilename()).toMatch(/^discharge-summary-v\d+\.pdf$/);
});
