import { LANGUAGE_CODES } from "@/lib/languages";
import { z } from "zod";

export const PASSWORD_MIN = 12;

export const passwordSchema = z
  .string()
  .min(PASSWORD_MIN, `Use at least ${PASSWORD_MIN} characters`)
  .max(128, "Use at most 128 characters");

export const emailSchema = z.email("Enter a valid email address");

export const loginSchema = z.object({
  email: emailSchema,
  password: z.string().min(1, "Enter your password"),
});

export const registerSchema = z.object({
  full_name: z.string().trim().min(2, "Enter your full name").max(200),
  email: emailSchema,
  password: passwordSchema,
  organization_name: z.string().trim().min(2, "Enter your clinic or practice name").max(200),
  organization_type: z.enum(["individual", "clinic"]),
  preferred_language: z.enum(LANGUAGE_CODES),
  registration_number: z.string().trim().max(64),
  specialization: z.string().trim().max(200),
});

export const newPasswordSchema = z
  .object({ password: passwordSchema, confirm: z.string() })
  .refine((v) => v.password === v.confirm, { message: "Passwords do not match", path: ["confirm"] });

const PHONE = /^\+?[0-9 ()-]{6,20}$/;

/** Mirrors the backend PatientCreate rules so users get instant feedback. */
export const patientFormSchema = z
  .object({
    given_name: z.string().trim().min(1, "Enter the given name").max(100),
    family_name: z.string().trim().max(100),
    dob_mode: z.enum(["dob", "age"]),
    date_of_birth: z.string(),
    age_years: z.string(),
    gender: z.enum(["female", "male", "other", "unknown"]),
    phone: z.string().trim().refine((v) => v === "" || PHONE.test(v), "Enter a valid phone number"),
    email: z.string().trim().refine((v) => v === "" || z.email().safeParse(v).success, "Enter a valid email"),
    preferred_language: z.enum(LANGUAGE_CODES),
    address_line1: z.string().trim().max(200),
    city: z.string().trim().max(100),
    district: z.string().trim().max(100),
    state: z.string().trim().max(100),
    pincode: z.string().trim().refine((v) => v === "" || /^\d{6}$/.test(v), "PIN code has 6 digits"),
    ec_name: z.string().trim().max(200),
    ec_relation: z.string().trim().max(60),
    ec_phone: z.string().trim().refine((v) => v === "" || PHONE.test(v), "Enter a valid phone number"),
    abha: z.string().trim().max(100),
    medical_history_summary: z.string().max(5000),
  })
  .superRefine((v, ctx) => {
    if (v.dob_mode === "dob" && v.date_of_birth) {
      if (new Date(v.date_of_birth) > new Date()) {
        ctx.addIssue({ code: "custom", path: ["date_of_birth"], message: "Date of birth cannot be in the future" });
      }
    }
    if (v.dob_mode === "age" && v.age_years !== "") {
      const n = Number(v.age_years);
      if (!Number.isInteger(n) || n < 0 || n > 130) {
        ctx.addIssue({ code: "custom", path: ["age_years"], message: "Enter an age between 0 and 130" });
      }
    }
    if (v.ec_name && !v.ec_phone) {
      ctx.addIssue({ code: "custom", path: ["ec_phone"], message: "Add a phone number for the emergency contact" });
    }
    if (v.abha && /^\d{4}\s?\d{4}\s?\d{4}$/.test(v.abha)) {
      ctx.addIssue({ code: "custom", path: ["abha"], message: "This looks like an Aadhaar number. Do not store Aadhaar." });
    }
  });

export type PatientFormValues = z.infer<typeof patientFormSchema>;
