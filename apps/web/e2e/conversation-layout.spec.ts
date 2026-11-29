/**
 * A long conversation never pushes the controls off screen: only the turn list scrolls, the newest turn stays in
 * view, and the patient view shows the doctor's words large. AI providers are the development mocks.
 */
import { expect, test } from "@playwright/test";

import { registerAndSignIn } from "./helpers";

test("twenty turns: no page scrolling, latest turn and speaker buttons in view, patient view", async ({ page, request }) => {
  await registerAndSignIn(page, request, "Dr Kiran Rao");
  await page.goto("/translator");
  await page.getByLabel("Doctor speaks").selectOption("en");
  await page.getByLabel("Patient speaks").selectOption("kn");
  await page.getByRole("button", { name: "Start conversation" }).click();
  await page.getByRole("button", { name: "Patient agrees" }).click();
  const patientButton = page.getByRole("button", { name: /Patient speaking/ });
  await expect(patientButton).toBeEnabled({ timeout: 15_000 });

  const box = page.getByLabel("Type a message to translate");
  const turns = page.locator("[data-testid^=turn-]");
  for (let i = 0; i < 20; i++) {
    await box.fill(i % 2 === 0 ? "ನನಗೆ ಜ್ವರ ಇದೆ" : "How many days?"); // speaker from the language
    await box.press("Enter");
    await expect(turns.nth(i).getByTestId("translated-text")).toBeVisible();
  }

  // The page itself does not scroll; the controls and the newest turn are on screen
  const pageScrolls = await page.evaluate(() => document.documentElement.scrollHeight > window.innerHeight + 2);
  expect(pageScrolls).toBe(false);
  await expect(patientButton).toBeInViewport();
  await expect(page.getByRole("button", { name: /Doctor speaking/ })).toBeInViewport();
  await expect(turns.last()).toBeInViewport();
  // ...and the conversation uses the screen: the typing box sits just above the footer line at the bottom
  const gapBelow = await page.evaluate(() => {
    const footer = document.querySelector("footer")?.getBoundingClientRect().top ?? window.innerHeight;
    return footer - (document.getElementById("typed-text")?.getBoundingClientRect().bottom ?? 0);
  });
  expect(gapBelow).toBeLessThan(60);
  await expect(page.locator("footer")).toBeInViewport(); // the safety line stays visible too

  // Reading back: the list stays put and offers the new turns
  await page.getByRole("region", { name: "Conversation" }).evaluate((el) => el.scrollTo({ top: 0 }));
  await expect(turns.first()).toBeInViewport();
  await box.fill("How many days?");
  await box.press("Enter");
  await expect(turns).toHaveCount(21);
  const jump = page.getByRole("button", { name: /1 new/ });
  await expect(jump).toBeVisible();
  await expect(turns.first()).toBeInViewport(); // not yanked away from what the doctor was reading
  await box.press("Escape"); // leave the box, then End jumps to the latest
  await page.keyboard.press("End");
  await expect(turns.last()).toBeInViewport();
  await expect(jump).toBeHidden();

  // Patient view: the doctor's latest words, in the patient's language, large
  await page.keyboard.press("f");
  const view = page.getByRole("dialog", { name: "Patient view" });
  await expect(view.getByTestId("patient-view-text")).toHaveText("ಎಷ್ಟು ದಿನಗಳಿಂದ?");
  await expect(view.getByTestId("patient-view-text")).toHaveAttribute("lang", "kn");
  await page.keyboard.press("Escape");
  await expect(view).toBeHidden();

  // Doctor on the left (←), patient on the right (→), as on the screen
  const doctorCard = page.getByTestId("speaker-doctor");
  const patientCard = page.getByTestId("speaker-patient");
  const [d, p] = [await doctorCard.boundingBox(), await patientCard.boundingBox()];
  expect(d && p && d.x < p.x).toBe(true);
  await page.keyboard.press("ArrowLeft");
  await expect(doctorCard.getByRole("button", { name: "Stop & translate (←)" })).toBeVisible({ timeout: 15_000 });
  await expect(doctorCard.getByRole("status")).toContainText("Listening");
  await page.keyboard.press("ArrowLeft"); // stop (the fake microphone's turn is translated or reported, either is fine)
  await expect(doctorCard.getByRole("button", { name: "Doctor speaking (←)" })).toBeVisible({ timeout: 15_000 });
  await expect(patientCard.getByRole("button", { name: "Patient speaking (→)" })).toBeEnabled({ timeout: 20_000 });
});
