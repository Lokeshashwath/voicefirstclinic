"use client";

import { useMutation } from "@tanstack/react-query";
import { Languages, Mic, Stethoscope } from "lucide-react";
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
import { cn } from "@/lib/utils";

type Mode = "translate" | "record";

const MODES: { value: Mode; title: string; detail: string; icon: typeof Mic }[] = [
  {
    value: "translate",
    title: "Translate live",
    detail: "Different languages. Each side hears the other in their own language.",
    icon: Languages,
  },
  {
    value: "record",
    title: "Record only",
    detail: "Same language. No translation: the conversation is recorded for the clinical note.",
    icon: Mic,
  },
];

export function StartConsultationButton({ patientId, patientLanguage }: { patientId: string; patientLanguage: string }) {
  const router = useRouter();
  const recorded: LanguageCode = isLanguageCode(patientLanguage) ? patientLanguage : "en";
  const [open, setOpen] = useState(false);
  const [doctorLanguage, setDoctorLanguage] = useState<LanguageCode>("en");
  const [patientLang, setPatientLang] = useState<LanguageCode>(recorded);
  // Same language on record as the doctor's: most likely no translation is needed
  const [mode, setMode] = useState<Mode>(recorded === "en" ? "record" : "translate");
  const [shared, setShared] = useState<LanguageCode>(recorded);
  const [reason, setReason] = useState("");
  const [autoDetect, setAutoDetect] = useState(true);
  const create = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/consultations", {
      body: mode === "record"
        // Same language on both sides: the server records without translating (transcribe mode)
        ? { patient_id: patientId, doctor_language: shared, patient_language: shared, auto_detect: false, reason: reason || null }
        : {
            patient_id: patientId, doctor_language: doctorLanguage, patient_language: patientLang,
            auto_detect: autoDetect, reason: reason || null,
          },
    })),
    onSuccess: (c) => router.push(`/consultations/${c.id}`),
  });
  const sameLanguages = mode === "translate" && doctorLanguage === patientLang && !autoDetect;

  return (
    <>
      <Button onClick={() => setOpen(true)}><Stethoscope aria-hidden="true" /> Start conversation</Button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>Start a conversation</DialogTitle>
            <DialogDescription>
              Saved in this patient&apos;s record. When you finish, the AI drafts the clinical note and a prescription
              for you to check and approve.
            </DialogDescription>
          </DialogHeader>

          <fieldset className="grid gap-2 sm:grid-cols-2">
            <legend className="mb-2 text-sm font-medium">How will you talk?</legend>
            {MODES.map((m) => {
              const Icon = m.icon;
              const selected = mode === m.value;
              return (
                <label key={m.value}
                  className={cn("flex cursor-pointer gap-3 rounded-xl border p-3 transition-colors focus-within:ring-3 focus-within:ring-ring/50",
                    selected ? "border-primary bg-secondary" : "hover:bg-muted")}>
                  <input type="radio" name="conversation-mode" value={m.value} checked={selected}
                    onChange={() => setMode(m.value)} className="sr-only" />
                  <span className={cn("grid size-9 shrink-0 place-items-center rounded-[10px]",
                    selected ? "bg-primary text-primary-foreground" : "bg-muted text-muted-foreground")}>
                    <Icon className="size-[18px]" aria-hidden="true" />
                  </span>
                  <span className="grid gap-0.5">
                    <span className="text-sm font-semibold">{m.title}</span>
                    <span className="text-xs text-muted-foreground">{m.detail}</span>
                  </span>
                </label>
              );
            })}
          </fieldset>

          {mode === "record" ? (
            <div className="grid gap-3">
              <Field id="c-shared-lang" label="Language you both speak">
                <NativeSelect id="c-shared-lang" value={shared} onChange={(e) => setShared(e.target.value as LanguageCode)}>
                  <LanguageOptions />
                </NativeSelect>
              </Field>
              <p className="text-xs text-muted-foreground">
                Use the Doctor (←) and Patient (→) buttons so each part is labelled with who said it; the note
                depends on it. Nothing is translated or read aloud.
              </p>
            </div>
          ) : (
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
              {sameLanguages ? (
                <p className="text-xs text-warning-ink sm:col-span-2">
                  Both languages are the same, so nothing will be translated: choose Record only.
                </p>
              ) : null}
            </div>
          )}
          <Field id="c-reason" label="Reason for visit" hint="Optional">
            <Input id="c-reason" value={reason} maxLength={300} onChange={(e) => setReason(e.target.value)} />
          </Field>
          {create.isError ? <p className="text-sm text-destructive">{errorMessage(create.error)}</p> : null}
          <DialogFooter>
            <Button variant="outline" onClick={() => setOpen(false)}>Cancel</Button>
            <Button onClick={() => create.mutate()} disabled={create.isPending}>
              {create.isPending ? "Creating…" : mode === "record" ? "Continue: record only" : "Continue: translate live"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
