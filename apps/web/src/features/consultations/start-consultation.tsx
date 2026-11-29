"use client";

import { useMutation } from "@tanstack/react-query";
import { Stethoscope } from "lucide-react";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { LanguageOptions } from "@/components/language-options";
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
import { isLanguageCode, type LanguageCode } from "@/lib/languages";
import { api, errorMessage, unwrap } from "@/lib/api/client";


export function StartConsultationButton({ patientId, patientLanguage }: { patientId: string; patientLanguage: string }) {
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [doctorLanguage, setDoctorLanguage] = useState<LanguageCode>("en");
  const [patientLang, setPatientLang] = useState<LanguageCode>(isLanguageCode(patientLanguage) ? patientLanguage : "en");
  const [reason, setReason] = useState("");
  const [autoDetect, setAutoDetect] = useState(true);
  const create = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/consultations", {
      body: {
        patient_id: patientId, doctor_language: doctorLanguage, patient_language: patientLang,
        auto_detect: autoDetect, reason: reason || null,
      },
    })),
    onSuccess: (c) => router.push(`/consultations/${c.id}`),
  });

  return (
    <>
      <Button onClick={() => setOpen(true)}><Stethoscope aria-hidden="true" /> Start conversation</Button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Start a conversation</DialogTitle>
            <DialogDescription>
              Saved in this patient&apos;s record. If the languages differ, it is translated live. When you finish, the
              AI drafts the clinical note and a prescription for you to check and approve.
            </DialogDescription>
          </DialogHeader>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field id="c-doctor-lang" label="Doctor speaks">
              <NativeSelect id="c-doctor-lang" value={doctorLanguage} onChange={(e) => setDoctorLanguage(e.target.value as LanguageCode)}>
                <LanguageOptions native={false} />
              </NativeSelect>
            </Field>
            <Field id="c-patient-lang" label="Patient speaks">
              <NativeSelect id="c-patient-lang" value={patientLang} onChange={(e) => setPatientLang(e.target.value as LanguageCode)}>
                <LanguageOptions />
              </NativeSelect>
            </Field>
            <label className="flex items-start gap-2 text-sm sm:col-span-2">
              <input type="checkbox" className="mt-1" checked={autoDetect} onChange={(e) => setAutoDetect(e.target.checked)} />
              Detect the patient&apos;s language automatically (they may switch language)
            </label>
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
