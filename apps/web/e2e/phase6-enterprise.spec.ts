/**
 * Phase 6: two-factor sign-in, administration (departments, custom roles, audit log), DPDP export,
 * reports and plan usage. Synthetic data only.
 */
import { createHmac } from "node:crypto";

import { expect, test } from "@playwright/test";

import { PASSWORD, registerAndSignIn } from "./helpers";

function base32(secret: string): Buffer {
  const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
  let bits = "";
  for (const ch of secret.replace(/=+$/, "").toUpperCase()) bits += alphabet.indexOf(ch).toString(2).padStart(5, "0");
  const bytes = [];
  for (let i = 0; i + 8 <= bits.length; i += 8) bytes.push(parseInt(bits.slice(i, i + 8), 2));
  return Buffer.from(bytes);
}

/** RFC 6238 TOTP (SHA-1, 30 s, 6 digits), for the test only. */
function totp(secret: string, offsetSteps = 0): string {
  const step = Math.floor(Date.now() / 30000) + offsetSteps;
  const msg = Buffer.alloc(8);
  msg.writeBigUInt64BE(BigInt(step));
  const h = createHmac("sha1", base32(secret)).update(msg).digest();
  const o = (h[h.length - 1] ?? 0) & 0xf;
  const v = ((h.readUInt32BE(o) & 0x7fffffff) % 1_000_000).toString();
  return v.padStart(6, "0");
}

test("administrator secures the account with MFA and runs the organization", async ({ page, request }) => {
  const email = await registerAndSignIn(page, request, "Dr Meghana Rao");

  // Two-factor authentication
  await page.goto("/settings");
  await expect(page.getByTestId("mfa-status")).toHaveText("Off");
  await page.getByRole("button", { name: "Set up two-factor authentication" }).click();
  const secret = (await page.getByTestId("mfa-secret").textContent())?.trim() ?? "";
  expect(secret.length).toBeGreaterThan(20);
  await page.getByLabel("2. Enter the 6-digit code it shows").fill(totp(secret));
  await page.getByRole("button", { name: "Turn on" }).click();
  await expect(page.getByTestId("recovery-codes")).toBeVisible();
  await expect(page.getByTestId("mfa-status")).toHaveText("On");
  await expect(page.getByTestId("plan-card")).toContainText("Plan and usage");

  // Sign out and back in: the second factor is required
  await page.getByRole("button", { name: /sign out/i }).click();
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByText("Two-factor authentication", { exact: true })).toBeVisible();
  await page.getByLabel("Code").fill("000000");
  await page.getByRole("button", { name: "Verify" }).click();
  await expect(page.getByText("That code is not valid.")).toBeVisible();
  await page.getByLabel("Code").fill(totp(secret, 1)); // the enabling code's step is used up
  await page.getByRole("button", { name: "Verify" }).click();
  await expect(page.getByRole("heading", { name: "Welcome, Dr Meghana Rao" })).toBeVisible();

  // Administration: a department, a custom role, the audit log
  await page.getByRole("link", { name: "Administration" }).click();
  await page.getByRole("tab", { name: "Departments" }).click();
  await page.locator("#dept-name").fill("Cardiology");
  await page.getByRole("button", { name: "Add" }).click();
  await expect(page.getByRole("cell", { name: "Cardiology" }).first()).toBeVisible();
  await page.getByRole("tab", { name: "Roles" }).click();
  await page.locator("#role-name").fill("Records clerk");
  await page.getByLabel(/View patient records/).check();
  await page.getByRole("button", { name: "Create role" }).click();
  await expect(page.getByRole("cell", { name: "Records clerk" }).first()).toBeVisible();
  await page.getByRole("tab", { name: "Audit log" }).click();
  await expect(page.getByTestId("audit-table")).toContainText("role.create");
  await expect(page.getByTestId("audit-table")).toContainText("auth.mfa_enable");

  // DPDP access request: the patient's data package downloads
  await page.goto("/patients/new");
  await page.getByLabel("Given name").fill("Asha");
  await page.getByLabel("Family name").fill(`Synthetic${Date.now() % 100000}`);
  await page.getByLabel("Date of birth").fill("1990-04-12");
  await page.getByRole("button", { name: "Register patient" }).click();
  await page.getByRole("tab", { name: "Privacy" }).click();
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Export patient data" }).click();
  expect((await download).suggestedFilename()).toMatch(/^patient-data-.+\.zip$/);

  // Reports
  await page.getByRole("link", { name: "Reports" }).click();
  await expect(page.getByTestId("report")).toContainText("Time from draft to approval");
});
