/**
 * Workflow A (standalone translation) through the real UI, WebSocket and audio pipeline.
 * AI providers are the development mocks here; the same flow runs on Sarvam when SARVAM_API_KEY
 * is configured. No patient record or EHR is involved.
 */
import { expect, test } from "@playwright/test";

import { registerAndSignIn } from "./helpers";

test("Kannada patient and English doctor converse through the live translator", async ({ page, request }) => {
  await registerAndSignIn(page, request);

  await page.getByRole("link", { name: "Live Translator" }).click();
  await expect(page.getByRole("heading", { name: "Live Translator" })).toBeVisible();
  await page.getByLabel("Doctor speaks").selectOption("en");
  await page.getByLabel("Patient speaks").selectOption("kn");
  await page.getByRole("button", { name: "Start conversation" }).click();

  // Consent before anything is recorded; notice shown in Kannada, flagged as a draft translation
  await expect(page.getByText("Patient consent")).toBeVisible();
  await page.getByLabel("Notice language").selectOption("kn");
  await expect(page.getByText("Draft translation, pending professional review")).toBeVisible();
  await page.getByRole("button", { name: "Patient agrees" }).click();

  // Patient speaks (fake microphone), then stops to translate
  const patientButton = page.getByRole("button", { name: /Patient speaking/ });
  await expect(patientButton).toBeEnabled({ timeout: 15_000 });
  await patientButton.click();
  await expect(page.getByRole("status").filter({ hasText: "REC" })).toBeVisible();
  // Wait until the recorder has run for 2 s (a fixed sleep raced the microphone start under load).
  await expect(page.getByRole("status").filter({ hasText: /REC 00:0[2-9]/ })).toBeVisible({ timeout: 15_000 });
  await page.getByRole("button", { name: /Stop & translate/ }).click();

  const patientTurn = page.getByTestId("turn-patient").first();
  await expect(patientTurn.getByTestId("original-text")).toContainText("[MOCK ASR kn]", { timeout: 20_000 });
  await expect(patientTurn.getByTestId("translated-text")).toContainText("[MOCK kn→en]");
  await expect(patientTurn.getByTestId("confidence")).toBeVisible();
  await expect(patientTurn.getByRole("button", { name: "Replay" })).toBeVisible();

  // Doctor replies by typing; the reply is translated into Kannada
  await page.getByLabel("Type a message to translate").fill("How many days?");
  await page.getByRole("button", { name: "Translate" }).click();
  const doctorTurn = page.getByTestId("turn-doctor").first();
  await expect(doctorTurn.getByTestId("translated-text")).toHaveText("ಎಷ್ಟು ದಿನಗಳಿಂದ?", { timeout: 20_000 });

  // Doctor corrects the translation; the machine output stays available
  await doctorTurn.getByRole("button", { name: "Correct" }).click();
  await doctorTurn.getByLabel("Corrected translation").fill("ಎಷ್ಟು ದಿನಗಳಿಂದ ಜ್ವರ ಇದೆ?");
  await doctorTurn.getByRole("button", { name: "Save correction" }).click();
  await expect(doctorTurn.getByTestId("translated-text")).toHaveText("ಎಷ್ಟು ದಿನಗಳಿಂದ ಜ್ವರ ಇದೆ?");
  await expect(doctorTurn.getByText("Corrected by doctor")).toBeVisible();

  // Pause, resume, end
  await page.getByRole("button", { name: "Pause" }).click();
  await expect(page.getByRole("status").filter({ hasText: "PAUSED" })).toBeVisible();
  await expect(patientButton).toBeDisabled();
  await page.getByRole("button", { name: "Resume" }).click();
  // Ending cannot be undone, so it asks first: Esc keeps going, the prompt's End (or Enter) ends
  await page.getByRole("button", { name: "End" }).click();
  const confirmEnd = page.getByRole("alertdialog", { name: "End the conversation?" });
  await expect(confirmEnd).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(confirmEnd).toBeHidden();
  await page.keyboard.press("Shift+E"); // the keyboard shortcut opens the same prompt
  await confirmEnd.getByRole("button", { name: "End" }).click();
  await expect(page.getByText("This session has ended.")).toBeVisible();

  // History survives a reload and lists the conversation
  await page.reload();
  await expect(page.getByTestId("turn-patient")).toHaveCount(1);
  await expect(page.getByTestId("turn-doctor")).toHaveCount(1);
  await page.getByRole("link", { name: "All conversations" }).click();
  await expect(page.getByRole("row").filter({ hasText: "ended" })).toContainText("2");
});
