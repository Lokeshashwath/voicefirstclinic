"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Bot,
  Check,
  CheckCircle2,
  FileDown,
  History,
  Lightbulb,
  Loader2,
  Pencil,
  Plus,
  RefreshCw,
  Trash2,
  X,
  XCircle,
} from "lucide-react";
import { useMemo, useState } from "react";

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { NativeSelect } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import { api, errorMessage, unwrap, type Schemas } from "@/lib/api/client";
import { useAuth } from "@/lib/auth/auth-provider";
import { downloadFile } from "@/lib/download";
import { cn } from "@/lib/utils";
import { SyncBadge } from "@/features/integrations/sync-badge";
import { diffDrafts } from "@/features/scribe/version-diff";

type Note = Schemas["NoteOut"];
type Draft = Schemas["ScribeDraft"];
type Item = Schemas["NoteItem"];
type Section = Schemas["NoteSection"];
type SectionKey =
  | "chief_complaints" | "history_of_present_illness" | "past_medical_history" | "medication_history"
  | "allergy_history" | "review_of_systems" | "physical_examination" | "vitals" | "assessment" | "diagnosis"
  | "investigations" | "treatment_plan" | "follow_up_instructions";

export const SECTIONS: { key: SectionKey; label: string }[] = [
  { key: "chief_complaints", label: "Chief complaints" },
  { key: "history_of_present_illness", label: "History of present illness" },
  { key: "past_medical_history", label: "Past medical history" },
  { key: "medication_history", label: "Medication history" },
  { key: "allergy_history", label: "Allergy history" },
  { key: "review_of_systems", label: "Review of systems" },
  { key: "physical_examination", label: "Physical examination" },
  { key: "vitals", label: "Vitals" },
  { key: "assessment", label: "Assessment" },
  { key: "diagnosis", label: "Diagnosis" },
  { key: "investigations", label: "Investigations" },
  { key: "treatment_plan", label: "Treatment plan" },
  { key: "follow_up_instructions", label: "Follow-up instructions" },
];
const SECTION_LABEL = Object.fromEntries(SECTIONS.map((s) => [s.key, s.label]));

const PROVENANCE: Record<string, { label: string; className: string }> = {
  patient_reported: { label: "Patient-reported", className: "border-slate-300 text-slate-700" },
  doctor_observed: { label: "Doctor-observed", className: "border-primary/50 text-primary" },
  doctor_confirmed: { label: "Doctor-confirmed", className: "border-primary bg-primary text-primary-foreground" },
};

export function ProvenanceChip({ provenance }: { provenance: string }) {
  const p = PROVENANCE[provenance] ?? { label: provenance, className: "" };
  return <Badge variant="outline" className={cn("text-[10px]", p.className)}>{p.label}</Badge>;
}

function emptySection(): Section {
  return { status: "not_documented", items: [] };
}

export function useNote(noteId: string) {
  return useQuery({
    queryKey: ["note", noteId],
    queryFn: () => unwrap(api.GET("/api/v1/scribe/{note_id}", { params: { path: { note_id: noteId } } })),
    // Poll while the AI draft is being generated.
    refetchInterval: (q) => (["pending", "running"].includes(q.state.data?.generation_status ?? "") ? 1500 : false),
  });
}

export function NoteEditor({ noteId, onSelectSources }: {
  noteId: string;
  onSelectSources: (ids: string[]) => void;
}) {
  const qc = useQueryClient();
  const { can } = useAuth();
  const note = useNote(noteId);
  // Unsaved local edits, tied to the version they were based on (discarded if the server version moves on).
  const [local, setLocal] = useState<{ version: number; draft: Draft } | null>(null);
  const [editing, setEditing] = useState<string | null>(null);
  const [confirmApprove, setConfirmApprove] = useState(false);
  const [rejecting, setRejecting] = useState(false);
  const [showVersions, setShowVersions] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const data = note.data;
  const dirty = !!local && !!data && local.version === data.current_version;
  const draft: Draft | null = dirty ? local!.draft : (data?.content ?? null);

  const setNote = (n: Note) => {
    qc.setQueryData(["note", noteId], n);
    setLocal(null);
    setError(null);
    void qc.invalidateQueries({ queryKey: ["consultation"] });
  };
  const ifMatch = () => ({ "If-Match": `"${data?.current_version ?? 0}"` });
  const onError = (err: unknown) => setError(errorMessage(err));

  const save = useMutation({
    mutationFn: () => unwrap(api.PUT("/api/v1/scribe/{note_id}", {
      params: { path: { note_id: noteId }, header: ifMatch() },
      body: { content: draft!, change_summary: "Edited by doctor" },
    })),
    onSuccess: setNote, onError,
  });
  const regenerate = useMutation({
    mutationFn: (section: SectionKey) => unwrap(api.POST("/api/v1/scribe/{note_id}/sections/{section}/regenerate", {
      params: { path: { note_id: noteId, section }, header: ifMatch() } })),
    onSuccess: setNote, onError,
  });
  const resolve = useMutation({
    mutationFn: ({ id, accept }: { id: string; accept: boolean }) => {
      const path = accept
        ? "/api/v1/scribe/{note_id}/suggestions/{suggestion_id}/accept"
        : "/api/v1/scribe/{note_id}/suggestions/{suggestion_id}/dismiss";
      return unwrap(api.POST(path as "/api/v1/scribe/{note_id}/suggestions/{suggestion_id}/accept", {
        params: { path: { note_id: noteId, suggestion_id: id }, header: ifMatch() } }));
    },
    onSuccess: setNote, onError,
  });
  const approve = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/scribe/{note_id}/approve", {
      params: { path: { note_id: noteId }, header: ifMatch() } })),
    onSuccess: (n) => { setNote(n); setConfirmApprove(false); }, onError,
  });
  const reject = useMutation({
    mutationFn: (reason: string) => unwrap(api.POST("/api/v1/scribe/{note_id}/reject", {
      params: { path: { note_id: noteId } }, body: { reason } })),
    onSuccess: (n) => { setNote(n); setRejecting(false); }, onError,
  });
  const amend = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/scribe/{note_id}/amend", { params: { path: { note_id: noteId } } })),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["consultation"] }), onError,
  });

  const pendingSuggestions = useMemo(
    () => (draft?.ai_suggestions ?? []).filter((s) => s.state === "pending"), [draft]);

  if (note.isPending || !draft || !data) {
    return <Card><CardContent className="py-8 text-center text-sm text-muted-foreground">Loading note…</CardContent></Card>;
  }
  if (["pending", "running"].includes(data.generation_status)) {
    return (
      <Card>
        <CardContent className="flex items-center justify-center gap-2 py-10 text-sm" role="status">
          <Loader2 className="size-4 animate-spin" aria-hidden="true" /> Drafting the clinical note from the consultation…
        </CardContent>
      </Card>
    );
  }

  const isDraft = data.status === "draft";
  const editable = isDraft && can("note:edit");
  const busy = save.isPending || regenerate.isPending || resolve.isPending || approve.isPending;

  function update(section: SectionKey, items: Item[]) {
    const base = structuredClone(draft!);
    base.sections = { ...(base.sections ?? {}), [section]: { ...(base.sections?.[section] ?? emptySection()), items } };
    setLocal({ version: data!.current_version, draft: base });
  }

  return (
    <div className="grid gap-3" data-testid="note-editor">
      <Card size="sm">
        <CardContent className="flex flex-wrap items-center gap-2">
          <Badge variant={data.status === "approved" ? "default" : "secondary"} data-testid="note-status">
            {data.status === "approved" ? <CheckCircle2 aria-hidden="true" /> : null}{data.status}
          </Badge>
          <span className="text-xs text-muted-foreground">Version {data.current_version}</span>
          {data.status === "approved" ? <SyncBadge resourceType="clinical_note" resourceId={data.id} /> : null}
          {data.ai_meta?.is_mock ? <Badge variant="outline">AI: development mock</Badge> : null}
          {data.ai_generated && !data.ai_meta?.is_mock ? (
            <Badge variant="outline"><Bot aria-hidden="true" /> AI-assisted draft</Badge>
          ) : null}
          <div className="ml-auto flex flex-wrap gap-1.5">
            <Button size="sm" variant="ghost" onClick={() => setShowVersions((v) => !v)}>
              <History aria-hidden="true" /> Versions
            </Button>
            <Button size="sm" variant="outline" onClick={() => void downloadFile(`/api/v1/scribe/${noteId}/pdf`,
              `consultation-note-v${data.current_version}.pdf`).catch(onError)}>
              <FileDown aria-hidden="true" /> {isDraft ? "Draft PDF" : "PDF"}
            </Button>
            {editable ? (
              <Button size="sm" variant="secondary" disabled={!dirty || busy} onClick={() => save.mutate()}>
                {save.isPending ? "Saving…" : dirty ? "Save draft" : "Saved"}
              </Button>
            ) : null}
            {isDraft && can("note:approve") ? (
              <>
                <Button size="sm" variant="outline" onClick={() => setRejecting(true)} disabled={busy}>Reject</Button>
                <Button size="sm" onClick={() => setConfirmApprove(true)} disabled={busy || dirty}
                  title={dirty ? "Save your changes before approving" : undefined}>
                  <Check aria-hidden="true" /> Approve
                </Button>
              </>
            ) : null}
            {data.status === "approved" && can("note:approve") ? (
              <Button size="sm" variant="outline" onClick={() => amend.mutate()} disabled={amend.isPending}>Amend</Button>
            ) : null}
          </div>
        </CardContent>
      </Card>

      {data.generation_status === "failed" ? (
        <Alert variant="destructive">
          <AlertTitle>The AI draft could not be generated</AlertTitle>
          <AlertDescription>{data.generation_error} You can write the note yourself below.</AlertDescription>
        </Alert>
      ) : null}
      {data.status === "rejected" ? (
        <Alert><AlertTitle>Rejected</AlertTitle><AlertDescription>{data.rejection_reason}</AlertDescription></Alert>
      ) : null}
      {error ? <Alert variant="destructive"><AlertDescription>{error}</AlertDescription></Alert> : null}
      {showVersions ? <Versions noteId={noteId} /> : null}

      {pendingSuggestions.length > 0 && editable ? (
        <Card size="sm" className="border-warning/50 bg-warning/5" data-testid="suggestions">
          <CardHeader>
            <CardTitle className="flex items-center gap-2 text-sm">
              <Lightbulb className="size-4 text-warning" aria-hidden="true" /> AI suggestions: not verified
            </CardTitle>
          </CardHeader>
          <CardContent className="grid gap-2">
            {pendingSuggestions.map((s) => (
              <div key={s.id ?? s.text} className="flex flex-wrap items-start justify-between gap-2 rounded-md border bg-background p-2 text-sm">
                <div>
                  <span className="text-xs text-muted-foreground">{SECTION_LABEL[s.section]}: </span>{s.text}
                  {s.rationale ? <p className="text-xs text-muted-foreground">{s.rationale}</p> : null}
                </div>
                <div className="flex gap-1">
                  <Button size="sm" variant="outline" disabled={busy || dirty}
                    onClick={() => resolve.mutate({ id: s.id ?? "", accept: true })}>Add to note</Button>
                  <Button size="sm" variant="ghost" disabled={busy || dirty}
                    onClick={() => resolve.mutate({ id: s.id ?? "", accept: false })}>Dismiss</Button>
                </div>
              </div>
            ))}
          </CardContent>
        </Card>
      ) : null}

      {SECTIONS.map(({ key, label }) => {
        const section = draft.sections?.[key] ?? emptySection();
        const items = section.items ?? [];
        return (
          <section key={key} aria-labelledby={`sec-${key}`} className="rounded-lg border bg-background p-3"
            data-testid={`section-${key}`}>
            <div className="mb-1.5 flex items-center justify-between gap-2">
              <h3 id={`sec-${key}`} className="text-sm font-semibold text-primary">{label}</h3>
              {editable ? (
                <Button size="icon-sm" variant="ghost" aria-label={`Regenerate ${label}`} title="Regenerate with AI"
                  disabled={busy || dirty} onClick={() => regenerate.mutate(key)}>
                  <RefreshCw className={cn(regenerate.isPending && regenerate.variables === key && "animate-spin")} aria-hidden="true" />
                </Button>
              ) : null}
            </div>
            {items.length === 0 ? (
              <p className="text-xs text-muted-foreground">Not documented</p>
            ) : (
              <ul className="grid gap-1.5">
                {items.map((item, idx) => {
                  const id = `${key}-${item.id ?? idx}`;
                  return (
                    <li key={item.id ?? idx} className="group rounded-md p-1.5 hover:bg-muted/60">
                      {editing === id ? (
                        <ItemEditor item={item} onCancel={() => setEditing(null)} onSave={(next) => {
                          update(key, items.map((x, i) => (i === idx ? next : x)));
                          setEditing(null);
                        }} />
                      ) : (
                        <div className="flex items-start justify-between gap-2">
                          <button type="button" className="text-left text-sm"
                            onClick={() => onSelectSources(item.source_segment_ids ?? [])}
                            title={item.source_segment_ids?.length ? "Show where this was said" : "Entered by the doctor"}>
                            <span dir="auto">{item.text}</span>
                            <span className="mt-0.5 flex flex-wrap gap-1">
                              <ProvenanceChip provenance={item.provenance} />
                              {item.ai_generated && !item.edited_by_doctor ? <Badge variant="outline" className="text-[10px]">AI-drafted</Badge> : null}
                              {item.edited_by_doctor ? <Badge variant="outline" className="text-[10px]">Edited</Badge> : null}
                            </span>
                          </button>
                          {editable ? (
                            <span className="flex shrink-0 gap-0.5 opacity-60 group-hover:opacity-100">
                              <Button size="icon-xs" variant="ghost" aria-label="Edit item" onClick={() => setEditing(id)}>
                                <Pencil aria-hidden="true" />
                              </Button>
                              <Button size="icon-xs" variant="ghost" aria-label="Remove item"
                                onClick={() => update(key, items.filter((_, i) => i !== idx))}>
                                <Trash2 aria-hidden="true" />
                              </Button>
                            </span>
                          ) : null}
                        </div>
                      )}
                    </li>
                  );
                })}
              </ul>
            )}
            {editable ? (
              editing === `${key}-new` ? (
                <ItemEditor item={{ text: "", provenance: "doctor_confirmed", source_segment_ids: [], ai_generated: false,
                  edited_by_doctor: true }}
                  onCancel={() => setEditing(null)} onSave={(next) => {
                    update(key, [...items, { ...next, id: `new_${crypto.randomUUID()}` }]);
                    setEditing(null);
                  }} />
              ) : (
                <Button size="xs" variant="ghost" className="mt-1" onClick={() => setEditing(`${key}-new`)}>
                  <Plus aria-hidden="true" /> Add
                </Button>
              )
            ) : null}
          </section>
        );
      })}

      <Dialog open={confirmApprove} onOpenChange={setConfirmApprove}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Approve this note?</DialogTitle>
            <DialogDescription>
              You confirm you reviewed every section against the consultation. Approved notes cannot be edited;
              later changes are made as an amendment.
            </DialogDescription>
          </DialogHeader>
          <ul className="grid gap-1 text-sm">
            {pendingSuggestions.length > 0 ? (
              <li className="text-warning">{pendingSuggestions.length} AI suggestion(s) not reviewed (they will not be included).</li>
            ) : null}
            {data.ai_meta?.is_mock ? <li className="text-destructive">This draft was produced by a development mock, not real AI.</li> : null}
            <li>Version {data.current_version} will be approved and a PDF will be generated.</li>
          </ul>
          {approve.isError ? <p className="text-sm text-destructive">{errorMessage(approve.error)}</p> : null}
          <DialogFooter>
            <Button variant="outline" onClick={() => setConfirmApprove(false)}>Cancel</Button>
            <Button onClick={() => approve.mutate()} disabled={approve.isPending}>
              {approve.isPending ? "Approving…" : "Approve note"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <RejectDialog open={rejecting} onOpenChange={setRejecting} pending={reject.isPending}
        onReject={(reason) => reject.mutate(reason)} />
    </div>
  );
}

function ItemEditor({ item, onSave, onCancel }: { item: Item; onSave: (i: Item) => void; onCancel: () => void }) {
  const [text, setText] = useState(item.text);
  const [provenance, setProvenance] = useState<Item["provenance"]>(
    item.provenance === "ai_suggestion" ? "doctor_confirmed" : item.provenance);
  return (
    <div className="grid gap-2 rounded-md border p-2">
      <label className="sr-only" htmlFor={`item-${item.id ?? "new"}`}>Item text</label>
      <Textarea id={`item-${item.id ?? "new"}`} value={text} rows={2} onChange={(e) => setText(e.target.value)} autoFocus />
      <div className="flex flex-wrap items-center justify-between gap-2">
        <label className="flex items-center gap-2 text-xs">
          Source
          <NativeSelect className="h-7 w-44" value={provenance}
            onChange={(e) => setProvenance(e.target.value as Item["provenance"])}>
            <option value="patient_reported">Patient-reported</option>
            <option value="doctor_observed">Doctor-observed</option>
            <option value="doctor_confirmed">Doctor-confirmed</option>
          </NativeSelect>
        </label>
        <div className="flex gap-1">
          <Button size="sm" variant="ghost" onClick={onCancel}><X aria-hidden="true" /> Cancel</Button>
          <Button size="sm" disabled={!text.trim()} onClick={() => onSave({ ...item, text: text.trim(), provenance })}>
            <Check aria-hidden="true" /> Done
          </Button>
        </div>
      </div>
    </div>
  );
}

function RejectDialog({ open, onOpenChange, onReject, pending }: {
  open: boolean; onOpenChange: (o: boolean) => void; onReject: (reason: string) => void; pending: boolean;
}) {
  const [reason, setReason] = useState("");
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Reject this draft</DialogTitle>
          <DialogDescription>The draft is kept for the record but will not become part of the clinical record.</DialogDescription>
        </DialogHeader>
        <label htmlFor="reject-reason" className="text-sm font-medium">Reason</label>
        <Textarea id="reject-reason" value={reason} onChange={(e) => setReason(e.target.value)} rows={3} />
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>Cancel</Button>
          <Button variant="destructive" disabled={reason.trim().length < 3 || pending} onClick={() => onReject(reason.trim())}>
            <XCircle aria-hidden="true" /> Reject
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

const ORIGIN_LABEL: Record<string, string> = {
  ai_generated: "Drafted by AI", ai_regenerated_section: "Section regenerated by AI", human_edit: "Edited",
  approval: "Approved", rejection: "Rejected", amendment: "Amendment created",
};

function Versions({ noteId }: { noteId: string }) {
  const q = useQuery({
    queryKey: ["note-versions", noteId],
    queryFn: () => unwrap(api.GET("/api/v1/scribe/{note_id}/versions", { params: { path: { note_id: noteId } } })),
  });
  return (
    <Card size="sm">
      <CardHeader><CardTitle className="text-sm">Version history</CardTitle></CardHeader>
      <CardContent>
        {q.data ? (
          <ol className="grid gap-1 text-xs">
            {q.data.map((v) => (
              <li key={v.version} className="flex justify-between gap-2">
                <span>v{v.version} · {ORIGIN_LABEL[v.change_origin] ?? v.change_origin}{v.change_summary ? ` · ${v.change_summary}` : ""}</span>
                <span className="text-muted-foreground">{new Date(v.created_at).toLocaleString("en-IN")} · {v.content_sha256.slice(0, 8)}</span>
              </li>
            ))}
          </ol>
        ) : <p className="text-xs text-muted-foreground">Loading…</p>}
        {q.data && q.data.length > 1 ? <VersionCompare noteId={noteId} versions={q.data.map((v) => v.version)} /> : null}
      </CardContent>
    </Card>
  );
}

function VersionCompare({ noteId, versions }: { noteId: string; versions: number[] }) {
  const latest = versions[versions.length - 1] ?? 1;
  const [from, setFrom] = useState(versions[versions.length - 2] ?? 1);
  const [to, setTo] = useState(latest);
  const [open, setOpen] = useState(false);
  const q = useQuery({
    queryKey: ["note-versions", noteId, "content"],
    enabled: open,
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/scribe/{note_id}/versions", {
          params: { path: { note_id: noteId }, query: { include_content: true } },
        }),
      ),
  });
  const diff = useMemo(() => {
    const a = q.data?.find((v) => v.version === from)?.content;
    const b = q.data?.find((v) => v.version === to)?.content;
    return a && b ? diffDrafts(a, b, SECTIONS.map((s) => s.key)) : null;
  }, [q.data, from, to]);

  if (!open) {
    return (
      <Button variant="outline" size="sm" className="mt-2" onClick={() => setOpen(true)}>
        <History aria-hidden="true" /> Compare versions
      </Button>
    );
  }
  return (
    <div className="mt-3 grid gap-2 border-t pt-3 text-xs">
      <div className="flex flex-wrap items-center gap-2">
        <label htmlFor="diff-from">From</label>
        <NativeSelect id="diff-from" value={String(from)} onChange={(e) => setFrom(Number(e.target.value))}>
          {versions.map((v) => <option key={v} value={v}>v{v}</option>)}
        </NativeSelect>
        <label htmlFor="diff-to">to</label>
        <NativeSelect id="diff-to" value={String(to)} onChange={(e) => setTo(Number(e.target.value))}>
          {versions.map((v) => <option key={v} value={v}>v{v}</option>)}
        </NativeSelect>
      </div>
      {q.isPending ? <p className="text-muted-foreground">Loading…</p> : null}
      {q.isError ? <p role="alert" className="text-destructive">{errorMessage(q.error)}</p> : null}
      {diff && diff.length === 0 ? <p className="text-muted-foreground">No differences between v{from} and v{to}.</p> : null}
      {diff?.map((d) => (
        <section key={d.section} aria-label={`Changes in ${SECTION_LABEL[d.section] ?? d.section}`}>
          <h4 className="font-medium">{SECTION_LABEL[d.section] ?? d.section}</h4>
          <ul className="grid gap-1">
            {d.changes.map((c) =>
              c.kind === "added" ? (
                <li key={`a-${c.after.id ?? c.after.text}`} className="rounded bg-emerald-50 px-2 py-1 text-emerald-900">
                  <span className="font-medium">Added: </span>{c.after.text}
                </li>
              ) : c.kind === "removed" ? (
                <li key={`r-${c.before.id ?? c.before.text}`} className="rounded bg-red-50 px-2 py-1 text-red-900">
                  <span className="font-medium">Removed: </span><del>{c.before.text}</del>
                </li>
              ) : (
                <li key={`c-${c.after.id ?? c.after.text}`} className="rounded bg-amber-50 px-2 py-1 text-amber-950">
                  <span className="font-medium">Changed: </span><del>{c.before.text}</del> → {c.after.text}
                  {c.before.provenance !== c.after.provenance
                    ? ` (${PROVENANCE[c.before.provenance]?.label ?? c.before.provenance} → ${PROVENANCE[c.after.provenance]?.label ?? c.after.provenance})`
                    : ""}
                </li>
              ),
            )}
          </ul>
          {d.unchanged ? <p className="text-muted-foreground">{d.unchanged} unchanged</p> : null}
        </section>
      ))}
    </div>
  );
}
