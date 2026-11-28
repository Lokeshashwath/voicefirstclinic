"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useForm, useWatch } from "react-hook-form";

import { describedBy, Field } from "@/components/form/field";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import { api, ApiError, errorMessage, fieldErrors, unwrap, type Schemas } from "@/lib/api/client";
import { patientFormSchema, type PatientFormValues } from "@/lib/validation";
import { languageOptionLabel, LANGUAGES } from "@/lib/languages";

import { DuplicateWarning } from "./duplicate-warning";
import { EMPTY_PATIENT_FORM, toPatientPayload } from "./mapping";

type Patient = Schemas["PatientOut"];

interface Props {
  mode: "create" | "edit";
  patientId?: string;
  initial?: PatientFormValues;
  onSaved: (patient: Patient) => void;
  onCancel: () => void;
}

function useDebounced<T>(value: T, ms: number): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}

export function PatientForm({ mode, patientId, initial, onSaved, onCancel }: Props) {
  const form = useForm<PatientFormValues>({
    resolver: zodResolver(patientFormSchema),
    defaultValues: initial ?? EMPTY_PATIENT_FORM,
  });
  const { errors, isSubmitting } = form.formState;
  const [error, setError] = useState<string | null>(null);
  const [conflict, setConflict] = useState<Schemas["DuplicateCandidate"][] | null>(null);

  // Live duplicate pre-check while typing identifying fields.
  const [givenName, familyName, dob, phone, gender, dobMode] = useWatch({
    control: form.control,
    name: ["given_name", "family_name", "date_of_birth", "phone", "gender", "dob_mode"],
  });
  const dupInput = useDebounced({ givenName, familyName, dob, phone, gender, dobMode }, 500);
  const dupCheck = useQuery({
    queryKey: ["dup-check", dupInput, patientId],
    enabled: dupInput.givenName.trim().length >= 2,
    queryFn: () =>
      unwrap(
        api.POST("/api/v1/patients/duplicates/check", {
          body: {
            given_name: dupInput.givenName.trim(),
            family_name: dupInput.familyName.trim() || null,
            date_of_birth: dupInput.dobMode === "dob" && dupInput.dob ? dupInput.dob : null,
            phone: /^\+?[0-9 ()-]{6,20}$/.test(dupInput.phone.trim()) ? dupInput.phone.trim() : null,
            gender: dupInput.gender,
            exclude_patient_id: patientId ?? null,
          },
        }),
      ),
  });

  async function save(values: PatientFormValues, confirmNotDuplicate = false) {
    setError(null);
    try {
      const body = toPatientPayload(values, { includeIdentifiers: mode === "create" });
      const patient =
        mode === "create"
          ? await unwrap(
              api.POST("/api/v1/patients", {
                body,
                params: { query: { confirm_not_duplicate: confirmNotDuplicate } },
              }),
            )
          : await unwrap(
              api.PUT("/api/v1/patients/{patient_id}", {
                params: { path: { patient_id: patientId as string } },
                body: { ...body, identifiers: undefined } as Schemas["PatientUpdate"],
              }),
            );
      onSaved(patient);
    } catch (err) {
      if (err instanceof ApiError && err.code === "possible_duplicate") {
        setConflict((err.problem.extra?.candidates as Schemas["DuplicateCandidate"][] | undefined) ?? []);
        return;
      }
      for (const [field, message] of Object.entries(fieldErrors(err))) {
        if (field in EMPTY_PATIENT_FORM) form.setError(field as keyof PatientFormValues, { message });
      }
      setError(errorMessage(err));
    }
  }

  const reg = (name: keyof PatientFormValues) => ({
    id: name,
    "aria-invalid": !!errors[name],
    "aria-describedby": describedBy(name, errors[name]?.message),
    ...form.register(name),
  });

  return (
    <form onSubmit={form.handleSubmit((v) => save(v))} className="grid gap-4" noValidate>
      {error ? (
        <Alert variant="destructive">
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      ) : null}

      {conflict ? (
        <DuplicateWarning candidates={conflict} likely>
          <div className="mt-3 flex flex-wrap gap-2">
            <Button
              type="button"
              variant="outline"
              disabled={isSubmitting}
              onClick={form.handleSubmit((v) => save(v, true))}
            >
              This is a different person: create anyway
            </Button>
            <Button type="button" variant="ghost" onClick={() => setConflict(null)}>
              Keep editing
            </Button>
          </div>
        </DuplicateWarning>
      ) : dupCheck.data ? (
        <DuplicateWarning candidates={dupCheck.data.candidates} likely={dupCheck.data.is_likely_duplicate} />
      ) : null}

      <Card>
        <CardHeader>
          <CardTitle>Identity</CardTitle>
        </CardHeader>
        <CardContent className="grid gap-4 sm:grid-cols-2">
          <Field id="given_name" label="Given name" required error={errors.given_name?.message}>
            <Input autoComplete="off" {...reg("given_name")} />
          </Field>
          <Field id="family_name" label="Family name" error={errors.family_name?.message}>
            <Input autoComplete="off" {...reg("family_name")} />
          </Field>
          <Field id="dob_mode" label="Age information">
            <NativeSelect {...reg("dob_mode")}>
              <option value="dob">Date of birth known</option>
              <option value="age">Only approximate age known</option>
            </NativeSelect>
          </Field>
          {dobMode === "dob" ? (
            <Field id="date_of_birth" label="Date of birth" error={errors.date_of_birth?.message}>
              <Input type="date" max={new Date().toISOString().slice(0, 10)} {...reg("date_of_birth")} />
            </Field>
          ) : (
            <Field id="age_years" label="Age (years)" error={errors.age_years?.message}>
              <Input type="number" inputMode="numeric" min={0} max={130} {...reg("age_years")} />
            </Field>
          )}
          <Field id="gender" label="Gender">
            <NativeSelect {...reg("gender")}>
              <option value="female">Female</option>
              <option value="male">Male</option>
              <option value="other">Other</option>
              <option value="unknown">Unknown</option>
            </NativeSelect>
          </Field>
          <Field id="preferred_language" label="Preferred language">
            <NativeSelect {...reg("preferred_language")}>
              {LANGUAGES.map((l) => <option key={l.code} value={l.code}>{languageOptionLabel(l)}</option>)}
            </NativeSelect>
          </Field>
          {mode === "create" ? (
            <Field id="abha" label="ABHA number or address" hint="Optional. Never enter an Aadhaar number."
              error={errors.abha?.message}>
              <Input autoComplete="off" {...reg("abha")} />
            </Field>
          ) : null}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Contact</CardTitle>
        </CardHeader>
        <CardContent className="grid gap-4 sm:grid-cols-2">
          <Field id="phone" label="Phone" error={errors.phone?.message}>
            <Input type="tel" autoComplete="off" placeholder="+91 98xxx xxxxx" {...reg("phone")} />
          </Field>
          <Field id="email" label="Email" error={errors.email?.message}>
            <Input type="email" autoComplete="off" {...reg("email")} />
          </Field>
          <Field id="address_line1" label="Address" className="sm:col-span-2" error={errors.address_line1?.message}>
            <Input autoComplete="off" {...reg("address_line1")} />
          </Field>
          <Field id="city" label="City / town" error={errors.city?.message}>
            <Input autoComplete="off" {...reg("city")} />
          </Field>
          <Field id="district" label="District" error={errors.district?.message}>
            <Input autoComplete="off" {...reg("district")} />
          </Field>
          <Field id="state" label="State" error={errors.state?.message}>
            <Input autoComplete="off" {...reg("state")} />
          </Field>
          <Field id="pincode" label="PIN code" error={errors.pincode?.message}>
            <Input inputMode="numeric" autoComplete="off" {...reg("pincode")} />
          </Field>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Emergency contact</CardTitle>
        </CardHeader>
        <CardContent className="grid gap-4 sm:grid-cols-3">
          <Field id="ec_name" label="Contact name" error={errors.ec_name?.message}>
            <Input autoComplete="off" {...reg("ec_name")} />
          </Field>
          <Field id="ec_relation" label="Contact relation" error={errors.ec_relation?.message}>
            <Input autoComplete="off" {...reg("ec_relation")} />
          </Field>
          <Field id="ec_phone" label="Contact phone" error={errors.ec_phone?.message}>
            <Input type="tel" autoComplete="off" {...reg("ec_phone")} />
          </Field>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Medical history</CardTitle>
        </CardHeader>
        <CardContent>
          <Field id="medical_history_summary" label="History as reported"
            hint="Free text. Record allergies, conditions and medications in their own tabs after saving."
            error={errors.medical_history_summary?.message}>
            <Textarea rows={4} {...reg("medical_history_summary")} />
          </Field>
        </CardContent>
      </Card>

      <div className="flex justify-end gap-2">
        <Button type="button" variant="outline" onClick={onCancel}>
          Cancel
        </Button>
        <Button type="submit" size="lg" disabled={isSubmitting}>
          {isSubmitting ? "Saving…" : mode === "create" ? "Register patient" : "Save changes"}
        </Button>
      </div>
    </form>
  );
}
