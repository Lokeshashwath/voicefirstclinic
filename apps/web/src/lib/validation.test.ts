import { describe, expect, it } from "vitest";

import { EMPTY_PATIENT_FORM, fromPatient, toPatientPayload } from "@/features/patients/mapping";
import type { Schemas } from "@/lib/api/client";
import { newPasswordSchema, patientFormSchema, registerSchema } from "@/lib/validation";

const valid = { ...EMPTY_PATIENT_FORM, given_name: "Shwetha", family_name: "Gowda", date_of_birth: "1990-04-02" };

function issues(values: Record<string, unknown>) {
  const r = patientFormSchema.safeParse(values);
  return r.success ? {} : Object.fromEntries(r.error.issues.map((i) => [String(i.path[0]), i.message]));
}

describe("patientFormSchema", () => {
  it("accepts a minimal patient", () => {
    expect(patientFormSchema.safeParse(valid).success).toBe(true);
  });

  it("rejects a future date of birth", () => {
    expect(issues({ ...valid, date_of_birth: "2999-01-01" }).date_of_birth).toMatch(/future/);
  });

  it("rejects an Aadhaar-looking number in the ABHA field", () => {
    expect(issues({ ...valid, abha: "1234 5678 9012" }).abha).toMatch(/Aadhaar/);
  });

  it("requires a phone for the emergency contact", () => {
    expect(issues({ ...valid, ec_name: "Ravi" }).ec_phone).toBeDefined();
  });

  it("validates approximate age range", () => {
    expect(issues({ ...valid, dob_mode: "age", age_years: "200" }).age_years).toBeDefined();
    expect(patientFormSchema.safeParse({ ...valid, dob_mode: "age", age_years: "45" }).success).toBe(true);
  });

  it("validates PIN code and phone formats", () => {
    expect(issues({ ...valid, pincode: "1234" }).pincode).toBeDefined();
    expect(issues({ ...valid, phone: "call me" }).phone).toBeDefined();
  });
});

describe("password rules", () => {
  it("requires 12+ characters at registration", () => {
    const base = {
      full_name: "Dr A", email: "a@example.com", organization_name: "Clinic", organization_type: "clinic",
      preferred_language: "en", registration_number: "", specialization: "",
    };
    expect(registerSchema.safeParse({ ...base, password: "short" }).success).toBe(false);
    expect(registerSchema.safeParse({ ...base, password: "Correct-Horse-Battery-42" }).success).toBe(true);
  });

  it("requires matching confirmation", () => {
    const r = newPasswordSchema.safeParse({ password: "Correct-Horse-Battery-42", confirm: "different-password" });
    expect(r.success).toBe(false);
  });
});

describe("patient payload mapping", () => {
  it("sends date of birth OR age, never both, and omits empty sections", () => {
    const body = toPatientPayload({ ...valid, dob_mode: "age", age_years: "40" }, { includeIdentifiers: true });
    expect(body.date_of_birth).toBeNull();
    expect(body.age_years).toBe(40);
    expect(body.address).toBeNull();
    expect(body.emergency_contact).toBeNull();
    expect(body.identifiers).toBeUndefined();
  });

  it("maps ABHA number vs ABHA address", () => {
    expect(toPatientPayload({ ...valid, abha: "91-1234-5678-9012" }, { includeIdentifiers: true }).identifiers)
      .toEqual([{ system: "abha_number", value: "91-1234-5678-9012" }]);
    expect(toPatientPayload({ ...valid, abha: "shwetha@abdm" }, { includeIdentifiers: true }).identifiers?.[0]?.system)
      .toBe("abha_address");
  });

  it("round-trips an API patient into the form", () => {
    const api: Schemas["PatientOut"] = {
      id: "p1", mrn: "P000001", given_name: "Shwetha", family_name: "Gowda", full_name: "Shwetha Gowda",
      date_of_birth: "1990-04-02", age_years: 36, age_is_estimated: false, gender: "female", phone: "+91 98450 12345",
      email: null, address: { city: "Mysuru", pincode: "570001" }, preferred_language: "kn",
      emergency_contact: { name: "Ravi", relation: "spouse", phone: "+91 90000 00000" },
      medical_history_summary: null, identifiers: [], created_at: "2026-11-27T00:00:00Z", updated_at: "2026-11-27T00:00:00Z",
    };
    const form = fromPatient(api);
    expect(form.city).toBe("Mysuru");
    expect(form.ec_relation).toBe("spouse");
    const body = toPatientPayload(form, { includeIdentifiers: false });
    expect(body.phone).toBe("+91 98450 12345");
    expect(body.address?.pincode).toBe("570001");
  });
});

describe("languages", () => {
  it("has 11 voice and 12 text-only languages with unique codes", async () => {
    const { LANGUAGES, VOICE_LANGUAGES, TEXT_ONLY_LANGUAGES, hasVoice, textDir } = await import("@/lib/languages");
    expect(VOICE_LANGUAGES).toHaveLength(11);
    expect(TEXT_ONLY_LANGUAGES).toHaveLength(12);
    expect(new Set(LANGUAGES.map((l) => l.code)).size).toBe(23);
    expect(hasVoice("kn")).toBe(true);
    expect(hasVoice("ur")).toBe(false);
    expect(textDir("ur")).toBe("rtl");
    expect(textDir("hi")).toBe("ltr");
  });
});
