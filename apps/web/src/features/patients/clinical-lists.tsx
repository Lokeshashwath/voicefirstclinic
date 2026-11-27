"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Trash2 } from "lucide-react";
import type { FormEvent } from "react";

import { Field } from "@/components/form/field";
import { ErrorState } from "@/components/page-header";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { Skeleton } from "@/components/ui/skeleton";
import { api, errorMessage, unwrap, type Schemas } from "@/lib/api/client";

type Kind = "allergies" | "conditions" | "medications";

const SOURCE_LABEL: Record<string, string> = {
  patient_reported: "Patient-reported",
  clinician: "Clinician",
  prescribed: "Prescribed",
  ehr: "From EHR",
};

function useFacts<T>(patientId: string, kind: Kind) {
  return useQuery({
    queryKey: ["patient", patientId, kind],
    queryFn: async () => {
      const path = `/api/v1/patients/{patient_id}/${kind}` as const;
      return (await unwrap(
        api.GET(path as "/api/v1/patients/{patient_id}/allergies", { params: { path: { patient_id: patientId } } }),
      )) as unknown as T[];
    },
  });
}

function useFactMutations(patientId: string, kind: Kind) {
  const qc = useQueryClient();
  const invalidate = () => {
    void qc.invalidateQueries({ queryKey: ["patient", patientId] });
  };
  const create = useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      unwrap(
        api.POST(`/api/v1/patients/{patient_id}/${kind}` as "/api/v1/patients/{patient_id}/allergies", {
          params: { path: { patient_id: patientId } },
          body: body as Schemas["AllergyIn"],
        }),
      ),
    onSuccess: invalidate,
  });
  const remove = useMutation({
    mutationFn: (itemId: string) =>
      unwrap(
        api.DELETE(`/api/v1/patients/{patient_id}/${kind}/{item_id}` as "/api/v1/patients/{patient_id}/allergies/{item_id}", {
          params: { path: { patient_id: patientId, item_id: itemId } },
        }),
      ),
    onSuccess: invalidate,
  });
  return { create, remove };
}

function ListShell<T extends { id: string }>({
  query, empty, render, onRemove, canWrite,
}: {
  query: { isPending: boolean; isError: boolean; error: unknown; data: T[] | undefined; refetch: () => unknown };
  empty: string;
  render: (item: T) => React.ReactNode;
  onRemove: (id: string) => void;
  canWrite: boolean;
}) {
  if (query.isPending) return <Skeleton className="h-16" />;
  if (query.isError) return <ErrorState message={errorMessage(query.error)} onRetry={() => void query.refetch()} />;
  if (!query.data?.length) return <p className="text-sm text-muted-foreground">{empty}</p>;
  return (
    <ul className="divide-y rounded-lg border bg-background">
      {query.data.map((item) => (
        <li key={item.id} className="flex items-start justify-between gap-3 p-3">
          <div className="min-w-0">{render(item)}</div>
          {canWrite ? (
            <Button variant="ghost" size="icon-sm" aria-label="Remove entry" onClick={() => onRemove(item.id)}>
              <Trash2 aria-hidden="true" />
            </Button>
          ) : null}
        </li>
      ))}
    </ul>
  );
}

function formValues(e: FormEvent<HTMLFormElement>): Record<string, string> {
  return Object.fromEntries(
    [...new FormData(e.currentTarget).entries()].map(([k, v]) => [k, String(v).trim()]),
  );
}

function orNull(v: string | undefined): string | null {
  return v ? v : null;
}

export function AllergyList({ patientId, canWrite }: { patientId: string; canWrite: boolean }) {
  const query = useFacts<Schemas["AllergyOut"]>(patientId, "allergies");
  const { create, remove } = useFactMutations(patientId, "allergies");
  return (
    <div className="grid gap-4">
      <ListShell query={query} canWrite={canWrite} onRemove={(id) => remove.mutate(id)}
        empty="No allergies recorded. Absence of a record does not mean the patient has no allergies."
        render={(a) => (
          <>
            <div className="flex flex-wrap items-center gap-2 font-medium">
              {a.substance_text}
              <Badge variant={a.severity === "severe" ? "destructive" : "outline"}>{a.severity}</Badge>
              <Badge variant="secondary">{a.verification_status}</Badge>
            </div>
            <div className="text-sm text-muted-foreground">
              {a.reaction ? `${a.reaction} · ` : ""}
              {SOURCE_LABEL[a.source] ?? a.source}
            </div>
          </>
        )} />
      {canWrite ? (
        <form className="grid gap-3 rounded-lg border bg-background p-3 sm:grid-cols-4" onSubmit={(e) => {
          e.preventDefault();
          const v = formValues(e);
          if (!v.substance_text) return;
          create.mutate({ substance_text: v.substance_text, reaction: orNull(v.reaction), severity: v.severity,
            verification_status: v.verification_status, source: v.source }, { onSuccess: () => (e.target as HTMLFormElement).reset() });
        }}>
          <Field id="allergy-substance" label="Substance" required>
            <Input id="allergy-substance" name="substance_text" required />
          </Field>
          <Field id="allergy-reaction" label="Reaction">
            <Input id="allergy-reaction" name="reaction" />
          </Field>
          <Field id="allergy-severity" label="Severity">
            <NativeSelect id="allergy-severity" name="severity" defaultValue="unknown">
              <option value="unknown">Unknown</option><option value="mild">Mild</option>
              <option value="moderate">Moderate</option><option value="severe">Severe</option>
            </NativeSelect>
          </Field>
          <Field id="allergy-source" label="Source">
            <NativeSelect id="allergy-source" name="source" defaultValue="patient_reported">
              <option value="patient_reported">Patient-reported</option><option value="clinician">Clinician</option>
            </NativeSelect>
          </Field>
          <input type="hidden" name="verification_status" value="unconfirmed" />
          <MutationFooter error={create.error} pending={create.isPending} label="Add allergy" />
        </form>
      ) : null}
    </div>
  );
}

export function ConditionList({ patientId, canWrite }: { patientId: string; canWrite: boolean }) {
  const query = useFacts<Schemas["ConditionOut"]>(patientId, "conditions");
  const { create, remove } = useFactMutations(patientId, "conditions");
  return (
    <div className="grid gap-4">
      <ListShell query={query} canWrite={canWrite} onRemove={(id) => remove.mutate(id)} empty="No conditions recorded."
        render={(c) => (
          <>
            <div className="flex flex-wrap items-center gap-2 font-medium">
              {c.display_text}
              {c.code ? <Badge variant="outline">{c.code_system?.toUpperCase()} {c.code}</Badge> : null}
              <Badge variant="secondary">{c.clinical_status}</Badge>
            </div>
            <div className="text-sm text-muted-foreground">
              {c.onset_date ? `Since ${c.onset_date} · ` : ""}{SOURCE_LABEL[c.source] ?? c.source}
            </div>
          </>
        )} />
      {canWrite ? (
        <form className="grid gap-3 rounded-lg border bg-background p-3 sm:grid-cols-4" onSubmit={(e) => {
          e.preventDefault();
          const v = formValues(e);
          if (!v.display_text) return;
          create.mutate({ display_text: v.display_text, code: orNull(v.code), code_system: v.code ? "icd10" : null,
            onset_date: orNull(v.onset_date), source: v.source }, { onSuccess: () => (e.target as HTMLFormElement).reset() });
        }}>
          <Field id="cond-text" label="Condition" required className="sm:col-span-2">
            <Input id="cond-text" name="display_text" required />
          </Field>
          <Field id="cond-code" label="ICD-10 code" hint="Optional">
            <Input id="cond-code" name="code" />
          </Field>
          <Field id="cond-onset" label="Onset date">
            <Input id="cond-onset" name="onset_date" type="date" />
          </Field>
          <input type="hidden" name="source" value="clinician" />
          <MutationFooter error={create.error} pending={create.isPending} label="Add condition" />
        </form>
      ) : null}
    </div>
  );
}

export function MedicationList({ patientId, canWrite }: { patientId: string; canWrite: boolean }) {
  const query = useFacts<Schemas["MedicationOut"]>(patientId, "medications");
  const { create, remove } = useFactMutations(patientId, "medications");
  return (
    <div className="grid gap-4">
      <ListShell query={query} canWrite={canWrite} onRemove={(id) => remove.mutate(id)}
        empty="No current medications recorded."
        render={(m) => (
          <>
            <div className="flex flex-wrap items-center gap-2 font-medium">
              {m.name_text}
              <Badge variant="secondary">{m.status}</Badge>
            </div>
            <div className="text-sm text-muted-foreground">
              {[m.dose_text, m.frequency_text, m.route].filter(Boolean).join(" · ") || "Dose not recorded"} ·{" "}
              {SOURCE_LABEL[m.source] ?? m.source}
            </div>
          </>
        )} />
      {canWrite ? (
        <form className="grid gap-3 rounded-lg border bg-background p-3 sm:grid-cols-4" onSubmit={(e) => {
          e.preventDefault();
          const v = formValues(e);
          if (!v.name_text) return;
          create.mutate({ name_text: v.name_text, dose_text: orNull(v.dose_text), frequency_text: orNull(v.frequency_text),
            source: v.source }, { onSuccess: () => (e.target as HTMLFormElement).reset() });
        }}>
          <Field id="med-name" label="Medicine" required>
            <Input id="med-name" name="name_text" required />
          </Field>
          <Field id="med-dose" label="Dose">
            <Input id="med-dose" name="dose_text" placeholder="e.g. 500 mg" />
          </Field>
          <Field id="med-freq" label="Frequency">
            <Input id="med-freq" name="frequency_text" placeholder="e.g. twice daily" />
          </Field>
          <Field id="med-source" label="Source">
            <NativeSelect id="med-source" name="source" defaultValue="patient_reported">
              <option value="patient_reported">Patient-reported</option><option value="clinician">Clinician</option>
            </NativeSelect>
          </Field>
          <MutationFooter error={create.error} pending={create.isPending} label="Add medication" />
        </form>
      ) : null}
    </div>
  );
}

function MutationFooter({ error, pending, label }: { error: unknown; pending: boolean; label: string }) {
  return (
    <div className="flex flex-wrap items-center justify-end gap-3 sm:col-span-4">
      {error ? (
        <Alert variant="destructive" className="flex-1 py-1.5">
          <AlertDescription>{errorMessage(error)}</AlertDescription>
        </Alert>
      ) : null}
      <Button type="submit" variant="secondary" disabled={pending}>
        {pending ? "Saving…" : label}
      </Button>
    </div>
  );
}
