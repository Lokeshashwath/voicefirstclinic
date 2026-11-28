"use client";

import { useMutation } from "@tanstack/react-query";
import { Stethoscope } from "lucide-react";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { Field } from "@/components/form/field";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { isLanguageCode, languageOptionLabel, LANGUAGES, type LanguageCode } from "@/lib/languages";
import { api, errorMessage, unwrap } from "@/lib/api/client";


export function StartConsultationButton({ patientId, patientLanguage }: { patientId: string; patientLanguage: string }) {
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [doctorLanguage, setDoctorLanguage] = useState<LanguageCode>("en");
  const [patientLang, setPatientLang] = useState<LanguageCode>(isLanguageCode(patientLanguage) ? patientLanguage : "en");
  const [reason, setReason] = useState("");
  const create = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/consultations", {
      body: { patient_id: patientId, doctor_language: doctorLanguage, patient_language: patientLang, reason: reason || null },
    })),
    onSuccess: (c) => router.push(`/consultations/${c.id}`),
  });

  return (
    <>
      <Button onClick={() => setOpen(true)}><Stethoscope aria-hidden="true" /> Start consultation</Button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Start a consultation</DialogTitle>
            <DialogDescription>
              If the languages differ, the conversation is translated live. The clinical note is drafted when you stop.
            </DialogDescription>
          </DialogHeader>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field id="c-doctor-lang" label="Doctor speaks">
              <NativeSelect id="c-doctor-lang" value={doctorLanguage} onChange={(e) => setDoctorLanguage(e.target.value as LanguageCode)}>
                {LANGUAGES.map((l) => <option key={l.code} value={l.code}>{l.name}</option>)}
              </NativeSelect>
            </Field>
            <Field id="c-patient-lang" label="Patient speaks">
              <NativeSelect id="c-patient-lang" value={patientLang} onChange={(e) => setPatientLang(e.target.value as LanguageCode)}>
                {LANGUAGES.map((l) => <option key={l.code} value={l.code}>{languageOptionLabel(l)}</option>)}
              </NativeSelect>
            </Field>
            <Field id="c-reason" label="Reason for visit" hint="Optional" className="sm:col-span-2">
              <Input id="c-reason" value={reason} maxLength={300} onChange={(e) => setReason(e.target.value)} />
            </Field>
          </div>
          {create.isError ? <p className="text-sm text-destructive">{errorMessage(create.error)}</p> : null}
          <DialogFooter>
            <Button variant="outline" onClick={() => setOpen(false)}>Cancel</Button>
            <Button onClick={() => create.mutate()} disabled={create.isPending}>
              {create.isPending ? "Creating…" : "Continue"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
