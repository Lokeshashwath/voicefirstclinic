"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, Search } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { ErrorState } from "@/components/page-header";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { NativeSelect } from "@/components/ui/native-select";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { api, errorMessage, type Schemas, unwrap } from "@/lib/api/client";
import { useAuth } from "@/lib/auth/auth-provider";

import { when } from "./labels";

type Staged = Schemas["StagedRecordOut"];

function str(v: unknown): string {
  return typeof v === "string" || typeof v === "number" ? String(v) : "";
}

export function patientLabel(p: Record<string, unknown>): string {
  const name = [str(p.given_name), str(p.family_name)].filter(Boolean).join(" ");
  return [name || "Unnamed", p.birth_date ? `born ${str(p.birth_date)}` : null, str(p.gender) || null].filter(Boolean).join(" · ");
}

export function recordLine(r: Staged): string {
  const p = r.payload;
  if (r.resource_type === "allergy") return [str(p.substance), p.reaction ? `reaction: ${str(p.reaction)}` : "", p.severity && p.severity !== "unknown" ? str(p.severity) : ""].filter(Boolean).join(" · ");
  if (r.resource_type === "condition") return [str(p.display), p.clinical_status ? str(p.clinical_status) : "", p.onset_date ? `since ${str(p.onset_date)}` : ""].filter(Boolean).join(" · ");
  if (r.resource_type === "medication") return [str(p.name), str(p.dose), str(p.status)].filter(Boolean).join(" · ");
  if (r.resource_type === "observation") return [str(p.display), p.value_quantity != null ? `${str(p.value_quantity)} ${str(p.unit)}` : str(p.value_text)].filter(Boolean).join(": ");
  if (r.resource_type === "encounter") return [str(p.encounter_type), str(p.status), p.start ? when(str(p.start)) : ""].filter(Boolean).join(" · ");
  return patientLabel(p);
}

/** Search a connected EHR and stage a patient for review. Results are labelled with their source. */
export function EhrPatientSearch({ sources, initialFamily = "", compact = false }: {
  sources: { id: string; name: string }[]; initialFamily?: string; compact?: boolean;
}) {
  const router = useRouter();
  const inbound = sources;
  const [connId, setConnId] = useState(inbound[0]?.id ?? "");
  const [family, setFamily] = useState(initialFamily);
  const [given, setGiven] = useState("");
  const [idValue, setIdValue] = useState("");
  const [idSystem, setIdSystem] = useState("");
  const search = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/integrations/connections/{connection_id}/patients/search", {
      params: { path: { connection_id: connId } },
      body: { family_name: family || null, given_name: given || null, identifier_value: idValue || null, identifier_system: idSystem || null },
    })),
  });
  const stage = useMutation({
    mutationFn: (externalId: string) => unwrap(api.POST("/api/v1/integrations/connections/{connection_id}/patients/stage", {
      params: { path: { connection_id: connId } },
      body: { external_patient_id: externalId, include: ["allergies", "conditions", "medications", "observations", "encounters"] },
    })),
    onSuccess: (out) => router.push(`/integrations/staged/${out.patient_record.id}`),
  });
  if (inbound.length === 0) return <p className="text-sm text-muted-foreground">No active connection can import patients. Test a FHIR or REST connection first.</p>;
  const source = inbound.find((c) => c.id === connId)?.name ?? "EHR";
  return (
    <div className="grid gap-3">
      <form className="flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); search.mutate(); }} aria-label="Search the EHR">
        <div className="grid gap-1">
          <Label htmlFor="ehr-conn">EHR</Label>
          <NativeSelect id="ehr-conn" value={connId} onChange={(e) => setConnId(e.target.value)}>{inbound.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</NativeSelect>
        </div>
        <div className="grid gap-1"><Label htmlFor="ehr-family">Family name</Label><Input id="ehr-family" value={family} onChange={(e) => setFamily(e.target.value)} /></div>
        {!compact ? (
          <>
            <div className="grid gap-1"><Label htmlFor="ehr-given">Given name</Label><Input id="ehr-given" value={given} onChange={(e) => setGiven(e.target.value)} /></div>
            <div className="grid gap-1"><Label htmlFor="ehr-id-system">Identifier system</Label><Input id="ehr-id-system" value={idSystem} onChange={(e) => setIdSystem(e.target.value)} placeholder="urn:hospital:mrn" /></div>
            <div className="grid gap-1"><Label htmlFor="ehr-id">Identifier</Label><Input id="ehr-id" value={idValue} onChange={(e) => setIdValue(e.target.value)} /></div>
          </>
        ) : null}
        <Button type="submit" disabled={search.isPending}><Search aria-hidden="true" /> Search EHR</Button>
      </form>
      {search.isError ? <Alert variant="destructive"><AlertDescription>{errorMessage(search.error)}</AlertDescription></Alert> : null}
      {stage.isError ? <Alert variant="destructive"><AlertDescription>{errorMessage(stage.error)}</AlertDescription></Alert> : null}
      {search.data ? (
        search.data.length === 0 ? <p className="text-sm text-muted-foreground">No patients found in {source}.</p> : (
          <Table data-testid="ehr-results">
            <TableHeader><TableRow><TableHead>Patient (from {source})</TableHead><TableHead>Identifiers</TableHead><TableHead>In this clinic</TableHead><TableHead /></TableRow></TableHeader>
            <TableBody>
              {search.data.map((p) => (
                <TableRow key={p.external_id ?? p.given_name}>
                  <TableCell>
                    <Badge variant="outline" className="mr-1.5">EHR</Badge>
                    {p.given_name} {p.family_name ?? ""}{p.birth_date ? ` · born ${p.birth_date}` : ""} · {p.gender}
                  </TableCell>
                  <TableCell className="text-xs">{p.identifiers.map((i) => i.value).join(", ") || "—"}</TableCell>
                  <TableCell>
                    {p.linked_patient_id ? <Link className="text-primary hover:underline" href={`/patients/${p.linked_patient_id}`}>Linked</Link>
                      : p.local_matches.length ? `${p.local_matches.length} possible match(es)` : "Not in this clinic"}
                  </TableCell>
                  <TableCell>
                    <Button size="sm" variant="outline" disabled={!p.external_id || stage.isPending} onClick={() => p.external_id && stage.mutate(p.external_id)}>
                      <Download aria-hidden="true" /> {p.linked_patient_id ? "Fetch latest" : "Review import"}
                    </Button>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )
      ) : null}
    </div>
  );
}

export function StagedQueue() {
  const q = useQuery({
    queryKey: ["integration-staged"],
    queryFn: () => unwrap(api.GET("/api/v1/integrations/staged", { params: { query: { status: "staged" } } })),
  });
  if (q.isPending) return <Skeleton className="h-16" />;
  if (q.isError) return <ErrorState message={errorMessage(q.error)} onRetry={() => void q.refetch()} />;
  if (q.data.length === 0) return <p className="text-sm text-muted-foreground">Nothing waiting for review.</p>;
  return (
    <Table data-testid="staged-queue">
      <TableHeader><TableRow><TableHead>Patient</TableHead><TableHead>Source</TableHead><TableHead>Fetched</TableHead><TableHead /></TableRow></TableHeader>
      <TableBody>
        {q.data.map((r) => (
          <TableRow key={r.id}>
            <TableCell>{patientLabel(r.payload)}</TableCell>
            <TableCell>{r.connection_name}</TableCell>
            <TableCell>{when(r.fetched_at)}</TableCell>
            <TableCell><Link className="text-primary hover:underline" href={`/integrations/staged/${r.id}`}>Review</Link></TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

/** Review a staged EHR patient: link or create, choose which facts to import, or reject. Never automatic. */
export function StagedReview({ recordId }: { recordId: string }) {
  const router = useRouter();
  const qc = useQueryClient();
  const { can } = useAuth();
  const q = useQuery({
    queryKey: ["integration-staged", recordId],
    queryFn: () => unwrap(api.GET("/api/v1/integrations/staged/{record_id}", { params: { path: { record_id: recordId } } })),
  });
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [target, setTarget] = useState<string>("");
  const [confirmNew, setConfirmNew] = useState(false);
  const link = useMutation({
    mutationFn: (action: "link" | "create") => unwrap(api.POST("/api/v1/integrations/staged/{record_id}/link", {
      params: { path: { record_id: recordId } },
      body: { action, patient_id: action === "link" ? target || q.data?.patient_record.patient_id || null : null, confirm_not_duplicate: confirmNew, import_record_ids: [...selected] },
    })),
    onSuccess: (out) => {
      void qc.invalidateQueries({ queryKey: ["integration-staged"] });
      void qc.invalidateQueries({ queryKey: ["integration-summary"] });
      router.push(`/patients/${out.patient_id}`);
    },
  });
  const reject = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/integrations/staged/reject", { body: { record_ids: [recordId, ...(q.data?.records.filter((r) => r.status === "staged").map((r) => r.id) ?? [])] } })),
    onSuccess: () => { void qc.invalidateQueries({ queryKey: ["integration-staged"] }); router.push("/integrations"); },
  });
  if (q.isPending) return <Skeleton className="h-48" />;
  if (q.isError) return <ErrorState message={errorMessage(q.error)} onRetry={() => void q.refetch()} />;
  const { patient_record: p, records, local_matches: matches } = q.data;
  const importable = records.filter((r) => ["allergy", "condition", "medication"].includes(r.resource_type));
  const reference = records.filter((r) => !["allergy", "condition", "medication"].includes(r.resource_type));
  const linkedTo = p.patient_id;
  const writable = can("patient:write");
  const toggle = (id: string) => setSelected((s) => { const n = new Set(s); if (n.has(id)) n.delete(id); else n.add(id); return n; });
  return (
    <div className="grid gap-4" data-testid="staged-review">
      <Alert><AlertDescription>
        This data came from <strong>{p.connection_name}</strong> on {when(p.fetched_at)}. It is not part of the clinical record until you choose what to import.
      </AlertDescription></Alert>
      <Card size="sm">
        <CardHeader><CardTitle className="text-sm">Patient in {p.connection_name}</CardTitle></CardHeader>
        <CardContent className="grid gap-3">
          <p className="text-sm" data-testid="staged-patient"><Badge variant="outline" className="mr-1.5">EHR</Badge>{patientLabel(p.payload)} · id {p.external_id}</p>
          {linkedTo ? (
            <p className="text-sm">Linked to <Link className="text-primary hover:underline" href={`/patients/${linkedTo}`}>this clinic&apos;s patient</Link>.</p>
          ) : matches.length ? (
            <div className="grid gap-1">
              <Label htmlFor="link-target">Possible matches in this clinic</Label>
              <NativeSelect id="link-target" value={target} onChange={(e) => setTarget(e.target.value)}>
                <option value="">Choose a patient to link…</option>
                {matches.map((m) => <option key={m.patient_id} value={m.patient_id}>{m.full_name} · MRN {m.mrn} · {m.reasons.join(", ")} ({m.score})</option>)}
              </NativeSelect>
            </div>
          ) : <p className="text-sm text-muted-foreground">No similar patient in this clinic.</p>}
        </CardContent>
      </Card>
      <Card size="sm">
        <CardHeader><CardTitle className="text-sm">Choose what to add to the record</CardTitle></CardHeader>
        <CardContent className="grid gap-2">
          {importable.length === 0 ? <p className="text-sm text-muted-foreground">No allergies, conditions or medications were found.</p> : (
            <ul className="grid gap-1.5">
              {importable.map((r) => (
                <li key={r.id} className="flex items-start gap-2 text-sm">
                  <input id={`rec-${r.id}`} type="checkbox" className="mt-1" disabled={r.status !== "staged"} checked={selected.has(r.id)} onChange={() => toggle(r.id)} />
                  <label htmlFor={`rec-${r.id}`}>
                    <Badge variant="secondary" className="mr-1.5 capitalize">{r.resource_type}</Badge>{recordLine(r)}
                    {r.status !== "staged" ? <span className="ml-1.5 text-xs text-muted-foreground">({r.status})</span> : null}
                  </label>
                </li>
              ))}
            </ul>
          )}
          {reference.length ? (
            <details className="text-sm">
              <summary className="cursor-pointer text-muted-foreground">Shown for reference only ({reference.length})</summary>
              <ul className="mt-1 grid gap-1">{reference.map((r) => <li key={r.id}><Badge variant="outline" className="mr-1.5 capitalize">{r.resource_type}</Badge>{recordLine(r)}</li>)}</ul>
            </details>
          ) : null}
          <p className="text-xs text-muted-foreground">Imported items are labelled as coming from the EHR. Items already on the record are skipped.</p>
        </CardContent>
      </Card>
      {link.isError ? <Alert variant="destructive"><AlertDescription>{errorMessage(link.error)}</AlertDescription></Alert> : null}
      {writable && p.status !== "rejected" ? (
        <div className="flex flex-wrap items-center gap-2">
          {linkedTo || target ? (
            <Button onClick={() => link.mutate("link")} disabled={link.isPending}>{linkedTo ? "Import selected" : "Link to the chosen patient"}</Button>
          ) : (
            <>
              <Button onClick={() => link.mutate("create")} disabled={link.isPending || (matches.length > 0 && !confirmNew)}>Create new patient</Button>
              {matches.length ? (
                <label className="flex items-center gap-1.5 text-sm">
                  <input type="checkbox" checked={confirmNew} onChange={(e) => setConfirmNew(e.target.checked)} /> This is a different person from the matches above
                </label>
              ) : null}
            </>
          )}
          {!linkedTo ? <Button variant="outline" onClick={() => reject.mutate()} disabled={reject.isPending}>Reject</Button> : null}
        </div>
      ) : null}
    </div>
  );
}

/** Patients page (hybrid / integrated): offer the same search in the connected EHR, labelled as EHR results. */
export function EhrSearchPanel({ q }: { q: string }) {
  const sources = useQuery({
    queryKey: ["integration-sources"],
    queryFn: () => unwrap(api.GET("/api/v1/integrations/sources")),
    staleTime: 60_000,
  });
  const [open, setOpen] = useState(false);
  if (!sources.data?.length) return null;
  return (
    <Card size="sm" className="mt-4" data-testid="ehr-search-panel">
      <CardHeader><CardTitle className="text-sm">Not here? Search the hospital EHR</CardTitle></CardHeader>
      <CardContent>
        {open ? <EhrPatientSearch key={q} sources={sources.data} initialFamily={q} compact /> : (
          <Button variant="outline" size="sm" onClick={() => setOpen(true)}>
            <Search aria-hidden="true" /> Search {sources.data.map((s) => s.name).join(", ")}
          </Button>
        )}
      </CardContent>
    </Card>
  );
}
