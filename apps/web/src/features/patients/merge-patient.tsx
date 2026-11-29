"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Combine } from "lucide-react";
import { useState } from "react";

import { Field } from "@/components/form/field";
import { Alert, AlertDescription } from "@/components/ui/alert";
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
import { Textarea } from "@/components/ui/textarea";
import { api, errorMessage, unwrap, type Schemas } from "@/lib/api/client";

const TABLE_LABEL: Record<string, string> = {
  consultations: "consultations",
  encounters: "encounters",
  clinical_notes: "clinical notes",
  prescriptions: "prescriptions",
  discharge_summaries: "discharge summaries",
  medical_documents: "documents",
  patient_allergies: "allergies",
  patient_conditions: "conditions",
  patient_medications: "medications",
  patient_identifiers: "identifiers",
  consent_records: "consent records",
  translation_sessions: "translation sessions",
};

/**
 * Merge a duplicate record into this patient (the record to keep). Everything recorded on the duplicate moves
 * here; the duplicate is kept, marked as merged and hidden. Demographics are not combined: edit this record
 * afterwards if the duplicate held better details.
 */
export function MergePatientButton({ patient }: { patient: Schemas["PatientOut"] }) {
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const [term, setTerm] = useState("");
  const [picked, setPicked] = useState<Schemas["PatientSummary"] | null>(null);
  const [reason, setReason] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const search = useQuery({
    queryKey: ["patients", "merge-search", term],
    enabled: open && term.trim().length >= 2,
    queryFn: () => unwrap(api.GET("/api/v1/patients", { params: { query: { q: term.trim(), limit: 10 } } })),
  });
  const merge = useMutation({
    mutationFn: (duplicateId: string) =>
      unwrap(
        api.POST("/api/v1/patients/{patient_id}/merge", {
          params: { path: { patient_id: patient.id } },
          body: { duplicate_patient_id: duplicateId, reason },
        }),
      ),
    onSuccess: () => void qc.invalidateQueries(),
  });
  const reset = () => {
    setTerm("");
    setPicked(null);
    setReason("");
    setConfirmed(false);
    merge.reset();
  };
  const candidates = (search.data?.items ?? []).filter((p) => p.id !== patient.id);

  return (
    <>
      <Button variant="outline" onClick={() => setOpen(true)}>
        <Combine aria-hidden="true" /> Merge duplicate
      </Button>
      <Dialog open={open} onOpenChange={(o) => { setOpen(o); if (!o) reset(); }}>
        <DialogContent className="sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>Merge a duplicate into {patient.full_name} ({patient.mrn})</DialogTitle>
            <DialogDescription>
              Consultations, notes, prescriptions, documents, allergies and everything else on the duplicate move to
              this record. The duplicate is kept and marked as merged. This cannot be undone from the app.
            </DialogDescription>
          </DialogHeader>
          {merge.isSuccess ? (
            <Alert>
              <AlertDescription>
                Merged.{" "}
                {Object.entries(merge.data.moved)
                  .map(([t, n]) => `${n} ${TABLE_LABEL[t] ?? t.replaceAll("_", " ")}`)
                  .join(", ") || "Nothing else was recorded on the duplicate."}{" "}
                moved. Check the demographics on this record and edit them if the duplicate held better details.
              </AlertDescription>
            </Alert>
          ) : (
            <div className="grid gap-3">
              {!picked ? (
                <Field id="merge-search" label="Find the duplicate" hint="Name, MRN or phone">
                  <Input id="merge-search" value={term} onChange={(e) => setTerm(e.target.value)} autoComplete="off" />
                </Field>
              ) : null}
              {!picked && candidates.length ? (
                <ul className="grid gap-1" aria-label="Matching patients">
                  {candidates.map((c) => (
                    <li key={c.id}>
                      <button
                        type="button"
                        className="w-full rounded border px-3 py-2 text-left text-sm hover:bg-muted focus-visible:outline-2"
                        onClick={() => setPicked(c)}
                      >
                        <span className="font-medium">{c.full_name}</span>{" "}
                        <span className="font-mono text-muted-foreground">{c.mrn}</span>
                        <span className="text-muted-foreground">
                          {" "}· {c.age_years ?? "?"} y · {c.gender}{c.phone_last4 ? ` · phone …${c.phone_last4}` : ""}
                        </span>
                      </button>
                    </li>
                  ))}
                </ul>
              ) : null}
              {!picked && term.trim().length >= 2 && search.isSuccess && !candidates.length ? (
                <p className="text-sm text-muted-foreground">No other patient matches.</p>
              ) : null}
              {picked ? (
                <>
                  <div className="grid grid-cols-2 gap-2 text-sm">
                    <div className="rounded border p-2">
                      <p className="text-xs text-muted-foreground">Keep</p>
                      <p className="font-medium">{patient.full_name}</p>
                      <p className="font-mono text-xs">{patient.mrn}</p>
                      <p className="text-xs">{patient.date_of_birth ?? "no date of birth"}</p>
                    </div>
                    <div className="rounded border border-destructive/40 p-2">
                      <p className="text-xs text-muted-foreground">Merge away</p>
                      <p className="font-medium">{picked.full_name}</p>
                      <p className="font-mono text-xs">{picked.mrn}</p>
                      <p className="text-xs">
                        {picked.age_years ?? "?"} y · {picked.gender}{picked.phone_last4 ? ` · phone …${picked.phone_last4}` : ""}
                      </p>
                    </div>
                  </div>
                  <Button variant="ghost" size="sm" className="justify-self-start" onClick={() => setPicked(null)}>
                    Choose another record
                  </Button>
                  <Field id="merge-reason" label="Reason" hint="Recorded in the audit log">
                    <Textarea id="merge-reason" value={reason} maxLength={300} onChange={(e) => setReason(e.target.value)} />
                  </Field>
                  <label className="flex items-start gap-2 text-sm">
                    <input
                      type="checkbox"
                      className="mt-1"
                      checked={confirmed}
                      onChange={(e) => setConfirmed(e.target.checked)}
                    />
                    I checked name, date of birth and contact details: these two records are the same person.
                  </label>
                </>
              ) : null}
              {merge.isError ? <p role="alert" className="text-sm text-destructive">{errorMessage(merge.error)}</p> : null}
            </div>
          )}
          <DialogFooter>
            <Button variant="outline" onClick={() => setOpen(false)}>{merge.isSuccess ? "Close" : "Cancel"}</Button>
            {!merge.isSuccess ? (
              <Button
                variant="destructive"
                disabled={!picked || !confirmed || reason.trim().length < 5 || merge.isPending}
                onClick={() => picked && merge.mutate(picked.id)}
              >
                {merge.isPending ? "Merging…" : "Merge records"}
              </Button>
            ) : null}
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
