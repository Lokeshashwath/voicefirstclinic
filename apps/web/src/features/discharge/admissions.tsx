"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BedDouble, FileHeart, LogOut } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { Field } from "@/components/form/field";
import { ErrorState } from "@/components/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { api, errorMessage, unwrap, type Schemas } from "@/lib/api/client";
import { useAuth } from "@/lib/auth/auth-provider";

type Encounter = Schemas["EncounterOut"];

function nowLocal(): string {
  const d = new Date();
  d.setMinutes(d.getMinutes() - d.getTimezoneOffset());
  return d.toISOString().slice(0, 16);
}

const toIso = (local: string) => new Date(local).toISOString();
const show = (iso: string | null | undefined) => (iso ? new Date(iso).toLocaleString("en-IN") : "—");

export function Admissions({ patientId }: { patientId: string }) {
  const { can } = useAuth();
  const q = useQuery({
    queryKey: ["admissions", patientId],
    queryFn: () => unwrap(api.GET("/api/v1/encounters", { params: { query: { patient_id: patientId } } })),
  });
  if (q.isPending) return <Skeleton className="h-24" />;
  if (q.isError) return <ErrorState message={errorMessage(q.error)} onRetry={() => void q.refetch()} />;
  return (
    <div className="grid gap-3">
      {can("patient:write") ? <AdmitForm patientId={patientId} /> : null}
      {q.data.length === 0 ? <p className="text-sm text-muted-foreground">No admissions.</p> : q.data.map((e) => (
        <AdmissionCard key={e.id} encounter={e} />
      ))}
    </div>
  );
}

function AdmitForm({ patientId }: { patientId: string }) {
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const [admittedAt, setAdmittedAt] = useState(nowLocal());
  const [ward, setWard] = useState("");
  const [reason, setReason] = useState("");
  const [diagnosis, setDiagnosis] = useState("");
  const admit = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/encounters", { body: {
      patient_id: patientId, admitted_at: toIso(admittedAt), ward_bed: ward || null,
      admission_reason: reason || null, admission_diagnosis_text: diagnosis || null,
    } })),
    onSuccess: () => { setOpen(false); void qc.invalidateQueries({ queryKey: ["admissions", patientId] }); },
  });
  if (!open) return <Button variant="outline" className="w-fit" onClick={() => setOpen(true)}><BedDouble aria-hidden="true" /> Admit patient</Button>;
  return (
    <Card size="sm">
      <CardHeader><CardTitle className="text-sm">Admit as inpatient</CardTitle></CardHeader>
      <CardContent className="grid gap-3 sm:grid-cols-2">
        <Field id="admitted-at" label="Admitted at"><Input id="admitted-at" type="datetime-local" value={admittedAt} onChange={(e) => setAdmittedAt(e.target.value)} /></Field>
        <Field id="ward-bed" label="Ward / bed"><Input id="ward-bed" value={ward} onChange={(e) => setWard(e.target.value)} /></Field>
        <Field id="admission-reason" label="Reason for admission"><Input id="admission-reason" value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
        <Field id="admission-diagnosis" label="Admission diagnosis"><Input id="admission-diagnosis" value={diagnosis} onChange={(e) => setDiagnosis(e.target.value)} /></Field>
        {admit.isError ? <p role="alert" className="text-sm text-destructive sm:col-span-2">{errorMessage(admit.error)}</p> : null}
        <div className="flex gap-2 sm:col-span-2">
          <Button onClick={() => admit.mutate()} disabled={admit.isPending}>Admit</Button>
          <Button variant="ghost" onClick={() => setOpen(false)}>Cancel</Button>
        </div>
      </CardContent>
    </Card>
  );
}

function AdmissionCard({ encounter: e }: { encounter: Encounter }) {
  const qc = useQueryClient();
  const router = useRouter();
  const { can } = useAuth();
  const [discharging, setDischarging] = useState(false);
  const [dischargedAt, setDischargedAt] = useState(nowLocal());
  const [condition, setCondition] = useState("");
  const summaries = useQuery({
    queryKey: ["discharges", { encounterId: e.id }],
    queryFn: () => unwrap(api.GET("/api/v1/discharge", { params: { query: { encounter_id: e.id } } })),
  });
  const discharge = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/encounters/{encounter_id}/discharge", {
      params: { path: { encounter_id: e.id } }, body: { discharged_at: toIso(dischargedAt), discharge_condition: condition },
    })),
    onSuccess: () => { setDischarging(false); void qc.invalidateQueries({ queryKey: ["admissions"] }); void qc.invalidateQueries({ queryKey: ["discharge"] }); },
  });
  const start = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/discharge", { body: { encounter_id: e.id } })),
    onSuccess: (ds) => router.push(`/discharge/${ds.id}`),
  });
  const current = (summaries.data ?? []).find((s) => s.status === "draft") ?? (summaries.data ?? []).find((s) => s.status === "approved");

  return (
    <Card size="sm" data-testid="admission">
      <CardContent className="grid gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <Badge variant={e.status === "finished" ? "outline" : "default"}>{e.status === "finished" ? "discharged" : "admitted"}</Badge>
          <span className="text-sm">Admitted {show(e.admitted_at)}{e.ward_bed ? ` · ${e.ward_bed}` : ""}</span>
          {e.discharged_at ? <span className="text-sm text-muted-foreground">Discharged {show(e.discharged_at)} · {e.discharge_condition}</span> : null}
        </div>
        {e.admission_reason || e.admission_diagnosis_text ? (
          <p className="text-xs text-muted-foreground">{[e.admission_reason, e.admission_diagnosis_text].filter(Boolean).join(" · ")}</p>
        ) : null}
        <div className="flex flex-wrap gap-2">
          {current ? (
            <Link href={`/discharge/${current.id}`} className="inline-flex items-center gap-1 text-sm text-primary hover:underline">
              <FileHeart className="size-4" aria-hidden="true" /> Discharge summary ({current.status})
            </Link>
          ) : can("discharge:draft") ? (
            <Button size="sm" variant="outline" onClick={() => start.mutate()} disabled={start.isPending}>
              <FileHeart aria-hidden="true" /> Start discharge summary
            </Button>
          ) : null}
          {!e.discharged_at && can("patient:write") && !discharging ? (
            <Button size="sm" variant="ghost" onClick={() => setDischarging(true)}><LogOut aria-hidden="true" /> Record discharge</Button>
          ) : null}
        </div>
        {discharging ? (
          <div className="grid gap-2 sm:grid-cols-3 sm:items-end">
            <Field id={`discharged-${e.id}`} label="Discharged at"><Input id={`discharged-${e.id}`} type="datetime-local" value={dischargedAt} onChange={(ev) => setDischargedAt(ev.target.value)} /></Field>
            <Field id={`condition-${e.id}`} label="Condition at discharge"><Input id={`condition-${e.id}`} value={condition} onChange={(ev) => setCondition(ev.target.value)} /></Field>
            <div className="flex gap-1">
              <Button size="sm" disabled={condition.trim().length < 2 || discharge.isPending} onClick={() => discharge.mutate()}>Save discharge</Button>
              <Button size="sm" variant="ghost" onClick={() => setDischarging(false)}>Cancel</Button>
            </div>
            {discharge.isError ? <p role="alert" className="text-sm text-destructive sm:col-span-3">{errorMessage(discharge.error)}</p> : null}
          </div>
        ) : null}
        {start.isError ? <p role="alert" className="text-sm text-destructive">{errorMessage(start.error)}</p> : null}
      </CardContent>
    </Card>
  );
}
