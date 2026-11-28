"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, Scale, Trash2 } from "lucide-react";
import { useState } from "react";

import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { NativeSelect } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import { api, errorMessage, unwrap } from "@/lib/api/client";
import { useAuth } from "@/lib/auth/auth-provider";
import { downloadFile } from "@/lib/download";

const SCOPES = [
  { key: "audio", label: "Audio recordings" },
  { key: "transcripts", label: "Conversation transcripts and translations" },
  { key: "documents", label: "Stored files (PDFs and uploads)" },
  { key: "identity", label: "Name, contact details and identifiers (anonymize the record)" },
] as const;

/** DPDP Act requests for one patient: access (export), correction, erasure; legal hold. */
export function PatientPrivacy({ patientId, mrn }: { patientId: string; mrn: string }) {
  const { can } = useAuth();
  const qc = useQueryClient();
  const corrections = useQuery({
    queryKey: ["corrections", patientId],
    queryFn: () => unwrap(api.GET("/api/v1/privacy/correction-requests", { params: { query: { patient_id: patientId } } })),
  });
  const [exportError, setExportError] = useState<string | null>(null);
  const [details, setDetails] = useState("");
  const [via, setVia] = useState<"in_person" | "phone" | "email" | "letter" | "portal">("in_person");
  const [scope, setScope] = useState<Record<string, boolean>>({ audio: true, transcripts: true, documents: false, identity: false });
  const [reason, setReason] = useState("");
  const [hold, setHold] = useState("");
  const [done, setDone] = useState<string | null>(null);
  const logCorrection = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/privacy/correction-requests", { body: { patient_id: patientId, details, received_via: via } })),
    onSuccess: () => { setDetails(""); void qc.invalidateQueries({ queryKey: ["corrections", patientId] }); },
  });
  const resolve = useMutation({
    mutationFn: (v: { id: string; outcome: "corrected" | "declined" }) => unwrap(api.POST("/api/v1/privacy/correction-requests/{cid}/resolve", {
      params: { path: { cid: v.id } }, body: { outcome: v.outcome, response: v.outcome === "corrected" ? "The record was corrected." : "No change: the record was checked and is correct." },
    })),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["corrections", patientId] }),
  });
  const requestDeletion = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/privacy/deletion-requests", { body: { patient_id: patientId, scope: { audio: !!scope.audio, transcripts: !!scope.transcripts, documents: !!scope.documents, identity: !!scope.identity }, reason } })),
    onSuccess: () => { setReason(""); setDone("Deletion requested. Another administrator must approve it (Administration → Privacy)."); },
  });
  const legalHold = useMutation({
    mutationFn: (on: boolean) => unwrap(api.PUT("/api/v1/privacy/patients/{patient_id}/legal-hold", { params: { path: { patient_id: patientId } }, body: { on, reason: on ? hold : null } })),
    onSuccess: (_d, on) => { setHold(""); setDone(on ? "Legal hold set: deletion is blocked." : "Legal hold released."); },
  });
  const admin = can("org:manage");
  return (
    <div className="grid gap-3">
      {done ? <Alert><AlertDescription role="status">{done}</AlertDescription></Alert> : null}
      <Card size="sm">
        <CardHeader>
          <CardTitle className="text-sm">Access request</CardTitle>
          <CardDescription>A ZIP with everything held about the patient (data and approved PDFs). Hand it over through a verified channel.</CardDescription>
        </CardHeader>
        <CardContent>
          <Button variant="outline" onClick={() => downloadFile(`/api/v1/privacy/patients/${patientId}/export`, `patient-data-${mrn}.zip`).catch((e: unknown) => setExportError(errorMessage(e)))}>
            <Download aria-hidden="true" /> Export patient data
          </Button>
          {exportError ? <p role="alert" className="mt-2 text-sm text-destructive">{exportError}</p> : null}
        </CardContent>
      </Card>
      <Card size="sm">
        <CardHeader><CardTitle className="text-sm">Correction requests</CardTitle></CardHeader>
        <CardContent className="grid gap-2">
          {(corrections.data ?? []).map((c) => (
            <div key={c.id} className="flex flex-wrap items-center gap-2 rounded border p-2 text-sm">
              <Badge variant={c.status === "open" ? "default" : "secondary"}>{c.status}</Badge>
              <span className="flex-1">{c.details}</span>
              {c.status === "open" ? <>
                <Button size="xs" variant="outline" onClick={() => resolve.mutate({ id: c.id, outcome: "corrected" })}>Mark corrected</Button>
                <Button size="xs" variant="ghost" onClick={() => resolve.mutate({ id: c.id, outcome: "declined" })}>Decline</Button>
              </> : <span className="text-xs text-muted-foreground">{c.response}</span>}
            </div>
          ))}
          <form className="grid gap-2" onSubmit={(e) => { e.preventDefault(); logCorrection.mutate(); }} aria-label="Log a correction request">
            <Label htmlFor="corr-details">What the patient says is wrong</Label>
            <Textarea id="corr-details" rows={2} value={details} onChange={(e) => setDetails(e.target.value)} />
            <div className="flex items-center gap-2">
              <NativeSelect aria-label="Received via" value={via} onChange={(e) => setVia(e.target.value as typeof via)}>
                <option value="in_person">In person</option><option value="phone">Phone</option><option value="email">Email</option><option value="letter">Letter</option><option value="portal">Portal</option>
              </NativeSelect>
              <Button type="submit" size="sm" disabled={details.trim().length < 5}>Log request</Button>
            </div>
          </form>
        </CardContent>
      </Card>
      {admin ? (
        <Card size="sm">
          <CardHeader>
            <CardTitle className="text-sm">Erasure</CardTitle>
            <CardDescription>Signed clinical documents and the audit trail are kept as medical-records law requires. A second administrator must approve.</CardDescription>
          </CardHeader>
          <CardContent className="grid gap-2">
            {SCOPES.map((s) => (
              <label key={s.key} className="flex items-center gap-2 text-sm">
                <input type="checkbox" checked={!!scope[s.key]} onChange={(e) => setScope({ ...scope, [s.key]: e.target.checked })} /> {s.label}
              </label>
            ))}
            <Label htmlFor="del-reason">Reason (as the patient stated it)</Label>
            <Textarea id="del-reason" rows={2} value={reason} onChange={(e) => setReason(e.target.value)} />
            {requestDeletion.isError ? <Alert variant="destructive"><AlertDescription>{errorMessage(requestDeletion.error)}</AlertDescription></Alert> : null}
            <div><Button variant="destructive" onClick={() => requestDeletion.mutate()} disabled={reason.trim().length < 10 || !Object.values(scope).some(Boolean)}><Trash2 aria-hidden="true" /> Request deletion</Button></div>
            <div className="mt-2 grid gap-1 border-t pt-2">
              <Label htmlFor="hold-reason" className="flex items-center gap-1"><Scale className="size-4" aria-hidden="true" /> Legal hold</Label>
              <div className="flex gap-2">
                <Input id="hold-reason" value={hold} onChange={(e) => setHold(e.target.value)} placeholder="Reason, e.g. pending medico-legal case" />
                <Button variant="outline" onClick={() => legalHold.mutate(true)} disabled={hold.trim().length < 3}>Set hold</Button>
                <Button variant="ghost" onClick={() => legalHold.mutate(false)}>Release</Button>
              </div>
              {legalHold.isError ? <p role="alert" className="text-sm text-destructive">{errorMessage(legalHold.error)}</p> : null}
            </div>
          </CardContent>
        </Card>
      ) : null}
    </div>
  );
}
