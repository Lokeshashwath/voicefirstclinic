/**
 * Follow-ups across phases: merging a duplicate patient, the translation glossary, and the screen language.
 * Synthetic data only.
 */
import { expect, type Page, test } from "@playwright/test";

import { registerAndSignIn } from "./helpers";

async function registerPatient(page: Page, given: string, family: string, dob: string): Promise<string> {
  await page.goto("/patients/new");
  await page.getByLabel("Given name").fill(given);
  await page.getByLabel("Family name").fill(family);
  await page.getByLabel("Date of birth").fill(dob);
  await page.getByRole("button", { name: "Register patient" }).click();
  await expect(page.getByRole("heading", { name: `${given} ${family}` })).toBeVisible();
  return page.url().split("/patients/")[1] ?? "";
}

test("administrator merges a duplicate patient, approves a glossary term and switches the screen language", async ({ page, request }) => {
  await registerAndSignIn(page, request, "Dr Ananya Kulkarni");
  const tag = String(Date.now() % 100000);

  // Merge: two registrations of the same person (different spelling, so the duplicate check let both through)
  const dupId = await registerPatient(page, "Lakshmi", `Bhat${tag}`, "1965-02-11");
  const keepId = await registerPatient(page, "Laxmi", `Bhatt${tag}`, "1965-02-12");
  await page.getByRole("button", { name: "Merge duplicate" }).click();
  await page.getByLabel("Find the duplicate").fill(`Bhat${tag}`);
  await page.getByRole("list", { name: "Matching patients" }).getByRole("button", { name: new RegExp(`Lakshmi Bhat${tag}`) }).click();
  await page.getByLabel("Reason").fill("Registered twice at the front desk");
  await expect(page.getByRole("button", { name: "Merge records" })).toBeDisabled(); // confirmation box first
  await page.getByLabel(/these two records are the same person/).check();
  await page.getByRole("button", { name: "Merge records" }).click();
  await expect(page.getByText(/^Merged\./)).toBeVisible();
  await page.goto(`/patients/${dupId}`);
  await expect(page.getByText("This record was merged into another patient.")).toBeVisible();
  await page.getByRole("link", { name: "Open the patient record" }).click();
  await expect(page).toHaveURL(new RegExp(`/patients/${keepId}$`));

  // Glossary: propose, then approve (the signed-in doctor administers the clinic)
  await page.goto("/glossary");
  await page.getByLabel("Term").fill("sore throat");
  await page.getByLabel("Preferred translation").fill("ಗಂಟಲು ನೋವು");
  await page.getByRole("button", { name: "Propose" }).click();
  const row = page.getByRole("row", { name: /sore throat/ });
  await expect(row.getByText("Proposed")).toBeVisible();
  await row.getByRole("button", { name: "Approve" }).click();
  await expect(row.getByText("Approved")).toBeVisible();

  // Screen language: Kannada changes the navigation; documents are unaffected
  await page.goto("/settings");
  await page.getByLabel("Screen language").selectOption("kn");
  const nav = page.getByRole("complementary", { name: "ಮುಖ್ಯ ಸಂಚರಣೆ" });
  await expect(nav.getByRole("link", { name: "ರೋಗಿಗಳು" })).toBeVisible();
  await expect(page.getByText(/ಯಂತ್ರದ ಕರಡು/)).toBeVisible(); // the unreviewed-draft notice
  await page.getByLabel("ಪರದೆಯ ಭಾಷೆ").selectOption("en");
  await expect(page.getByRole("complementary", { name: "Main navigation" }).getByRole("link", { name: "Patients" })).toBeVisible();
});
