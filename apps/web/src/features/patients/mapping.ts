import type { Schemas } from "@/lib/api/client";
import type { PatientFormValues } from "@/lib/validation";

export const EMPTY_PATIENT_FORM: PatientFormValues = {
  given_name: "", family_name: "", dob_mode: "dob", date_of_birth: "", age_years: "", gender: "unknown",
  phone: "", email: "", preferred_language: "en", address_line1: "", city: "", district: "", state: "",
  pincode: "", ec_name: "", ec_relation: "", ec_phone: "", abha: "", medical_history_summary: "",
};

const orNull = (v: string): string | null => (v.trim() === "" ? null : v.trim());

/** Form values → API body (PatientCreate / PatientUpdate). */
export function toPatientPayload(v: PatientFormValues, { includeIdentifiers }: { includeIdentifiers: boolean }) {
  const address = {
    line1: orNull(v.address_line1), city: orNull(v.city), district: orNull(v.district),
    state: orNull(v.state), pincode: orNull(v.pincode),
  };
  const hasAddress = Object.values(address).some((x) => x !== null);
  const body: Schemas["PatientCreate"] = {
    given_name: v.given_name.trim(),
    family_name: orNull(v.family_name),
    date_of_birth: v.dob_mode === "dob" ? orNull(v.date_of_birth) : null,
    age_years: v.dob_mode === "age" && v.age_years !== "" ? Number(v.age_years) : null,
    gender: v.gender,
    phone: orNull(v.phone),
    email: orNull(v.email),
    address: hasAddress ? address : null,
    preferred_language: v.preferred_language,
    emergency_contact: v.ec_name.trim()
      ? { name: v.ec_name.trim(), relation: orNull(v.ec_relation), phone: v.ec_phone.trim() }
      : null,
    medical_history_summary: orNull(v.medical_history_summary),
  };
  if (includeIdentifiers && v.abha.trim()) {
    body.identifiers = [{ system: v.abha.includes("@") ? "abha_address" : "abha_number", value: v.abha.trim() }];
  }
  return body;
}

/** API patient → form values (edit page). */
export function fromPatient(p: Schemas["PatientOut"]): PatientFormValues {
  const abha = p.identifiers.find((i) => i.system.startsWith("abha"))?.value ?? "";
  return {
    given_name: p.given_name,
    family_name: p.family_name ?? "",
    dob_mode: p.date_of_birth || !p.age_is_estimated ? "dob" : "age",
    date_of_birth: p.date_of_birth ?? "",
    age_years: p.age_is_estimated && p.age_years !== null ? String(p.age_years) : "",
    gender: p.gender as PatientFormValues["gender"],
    phone: p.phone ?? "",
    email: p.email ?? "",
    preferred_language: p.preferred_language as PatientFormValues["preferred_language"],
    address_line1: p.address?.line1 ?? "",
    city: p.address?.city ?? "",
    district: p.address?.district ?? "",
    state: p.address?.state ?? "",
    pincode: p.address?.pincode ?? "",
    ec_name: p.emergency_contact?.name ?? "",
    ec_relation: p.emergency_contact?.relation ?? "",
    ec_phone: p.emergency_contact?.phone ?? "",
    abha,
    medical_history_summary: p.medical_history_summary ?? "",
  };
}

export const GENDER_LABEL: Record<string, string> = { female: "Female", male: "Male", other: "Other", unknown: "Unknown" };
export const LANGUAGE_LABEL: Record<string, string> = { en: "English", kn: "Kannada", hi: "Hindi" };

export function ageSex(p: { age_years: number | null; gender: string; age_is_estimated?: boolean }): string {
  const age = p.age_years === null ? "Age unknown" : `${p.age_is_estimated ? "~" : ""}${p.age_years} y`;
  return `${age} · ${GENDER_LABEL[p.gender] ?? p.gender}`;
}
