"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, CheckCircle2, CircleHelp, FileDown, Loader2, Lock, Pencil, Plus, Sparkles, Trash2, X } from "lucide-react";
import { useState } from "react";

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Textarea } from "@/components/ui/textarea";
import { DictationBox } from "@/features/prescriptions/rx-editor";
import { api, ApiError, authorizedFetch, errorMessage, unwrap, type Schemas } from "@/lib/api/client";
import { useAuth } from "@/lib/auth/auth-provider";
import { downloadFile } from "@/lib/download";
import { SyncBadge } from "@/features/integrations/sync-badge";

type Summary = Schemas["DischargeOut"];
type DItem = Schemas["DItem"];

export const SECTIONS: { key: string; title: string; record?: boolean }[] = [
  { key: "patient_information", title: "Patient information", record: true },
  { key: "admission_details", title: "Admission details", record: true },
  { key: "discharge_details", title: "Discharge details", record: true },
  { key: "chief_complaints", title: "Chief complaints" },
  { key: "history", title: "History" },
  { key: "admission_diagnosis", title: "Admission diagnosis" },
  { key: "investigations", title: "Investigations" },
  { key: "treatment_provided", title: "Treatment provided" },
  { key: "hospital_course", title: "Hospital course" },
  { key: "discharge_condition", title: "Discharge condition" },
  { key: "discharge_medications", title: "Discharge medications" },
  { key: "follow_up_instructions", title: "Follow-up instructions" },
  { key: "doctor_details", title: "Doctor details and signature", record: true },
];

export function useDischarge(id: string) {
  return useQuery({
    queryKey: ["discharge", id],
    queryFn: () => unwrap(api.GET("/api/v1/discharge/{ds_id}", { params: { path: { ds_id: id } } })),
    refetchInterval: (q) => (["pending", "running"].includes(q.state.data?.generation_status ?? "") ? 1500 : false),
  });
}

export function DischargeEditor({ id }: { id: string }) {
  const qc = useQueryClient();
  const { can } = useAuth();
  const q = useDischarge(id);
  const [error, setError] = useState<string | null>(null);
  const [confirm, setConfirm] = useState(false);
  const ds = q.data;
  const path = { ds_id: id };
  const ifMatch = () => ({ "If-Match": `"${ds?.current_version ?? 0}"` });
  const done = (next: Summary) => {
    qc.setQueryData(["discharge", id], next);
    void qc.invalidateQueries({ queryKey: ["discharges"] });
    setError(null);
  };
  const onError = (e: unknown) => setError(errorMessage(e));

  const dictate = useMutation({
    mutationFn: (text: string) => unwrap(api.POST("/api/v1/discharge/{ds_id}/dictation", { params: { path, header: ifMatch() }, body: { text } })),
    onSuccess: done, onError,
  });
  const dictateAudio = useMutation({
    mutationFn: async (audio: Blob) => {
      const form = new FormData();
      form.append("file", audio, "instructions.webm");
      const res = await authorizedFetch(`/api/v1/discharge/${id}/dictation/audio`, { method: "POST", body: form, headers: ifMatch() });
      if (!res.ok) throw new ApiError(await res.json());
      return (await res.json()) as Summary;
    },
    onSuccess: done, onError,
  });
  const generate = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/discharge/{ds_id}/generate", { params: { path, header: ifMatch() } })),
    onSuccess: done, onError,
  });
  const save = useMutation({
    mutationFn: (v: { key: string; items: { id?: string | null; text: string }[] }) =>
      unwrap(api.PUT("/api/v1/discharge/{ds_id}", { params: { path, header: ifMatch() }, body: { sections: { [v.key]: v.items } } })),
    onSuccess: done, onError,
  });
  const approve = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/discharge/{ds_id}/approve", { params: { path, header: ifMatch() } })),
    onSuccess: (r) => { done(r); setConfirm(false); void qc.invalidateQueries({ queryKey: ["documents"] }); },
    onError,
  });
  const amend = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/discharge/{ds_id}/amend", { params: { path } })),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["discharges"] }), onError,
  });

  if (q.isPending) return <Card><CardContent className="py-8 text-center text-sm text-muted-foreground">Loading…</CardContent></Card>;
  if (q.isError || !ds) return <Alert variant="destructive"><AlertDescription>{errorMessage(q.error)}</AlertDescription></Alert>;

  const isDraft = ds.status === "draft";
  const drafting = ["pending", "running"].includes(ds.generation_status);
  const editable = isDraft && can("discharge:draft") && !drafting;
  const busy = drafting || [dictate, dictateAudio, generate, save, approve].some((m) => m.isPending);

  return (
    <div className="grid gap-3" data-testid="discharge-editor">
      <Card size="sm">
        <CardContent className="flex flex-wrap items-center gap-2">
          <Badge variant={ds.status === "approved" ? "default" : "secondary"} data-testid="discharge-status">
            {ds.status === "approved" ? <CheckCircle2 aria-hidden="true" /> : null}{ds.status}
          </Badge>
          <span className="text-xs text-muted-foreground">Version {ds.current_version}</span>
          {ds.status === "approved" ? <SyncBadge resourceType="discharge_summary" resourceId={ds.id} /> : null}
          {ds.ai_meta?.is_mock ? <Badge variant="outline">AI: development mock</Badge> : null}
          <div className="ml-auto flex flex-wrap gap-1.5">
            <Button size="sm" variant="outline" onClick={() => void downloadFile(`/api/v1/discharge/${id}/pdf`,
              `discharge-summary-v${ds.current_version}.pdf`).catch(onError)}>
              <FileDown aria-hidden="true" /> {isDraft ? "Draft PDF" : "PDF"}
            </Button>
            {ds.status === "approved" && can("discharge:approve") ? (
              <Button size="sm" variant="outline" onClick={() => amend.mutate()} disabled={amend.isPending}>Amend</Button>
            ) : null}
          </div>
        </CardContent>
      </Card>

      {error ? <Alert variant="destructive"><AlertDescription>{error}</AlertDescription></Alert> : null}
      {ds.generation_status === "failed" ? (
        <Alert variant="destructive"><AlertTitle>The draft could not be written</AlertTitle><AlertDescription>{ds.generation_error}</AlertDescription></Alert>
      ) : null}

      {editable ? (
        <>
          <DictationBox busy={busy} pending={dictate.isPending || dictateAudio.isPending}
            onText={(t) => dictate.mutate(t)} onAudio={(b) => dictateAudio.mutate(b)}
            title="Discharge instructions" label="Discharge instructions" submitLabel="Add instructions"
            placeholder="e.g. Fever settled on the third day. Continue paracetamol. Follow up in OPD after one week."
            hint="Your instructions are a source the draft can cite." />
          {(ds.content.dictations ?? []).length ? (
            <ul className="grid gap-1 text-sm" aria-label="Dictated instructions">
              {(ds.content.dictations ?? []).map((d) => <li key={d.id} className="rounded border bg-muted/40 px-2 py-1">“{d.text}”</li>)}
            </ul>
          ) : null}
          <Button className="w-fit" onClick={() => generate.mutate()} disabled={busy}>
            <Sparkles aria-hidden="true" /> {ds.generation_status === "idle" ? "Draft summary" : "Redraft from sources"}
          </Button>
        </>
      ) : null}
      {drafting ? (
        <p role="status" className="flex items-center gap-2 text-sm"><Loader2 className="size-4 animate-spin" aria-hidden="true" />
          Drafting from the admission record, approved notes and prescriptions, and your instructions…</p>
      ) : null}

      <ol className="grid gap-2">
        {SECTIONS.map((s, n) => (
          <SectionCard key={s.key} number={n + 1} title={s.title} record={!!s.record}
            items={ds.content.sections?.[s.key]?.items ?? []} editable={editable && !s.record} busy={busy}
            onSave={(items) => save.mutate({ key: s.key, items })} />
        ))}
      </ol>

      {isDraft ? (
        <Card size="sm">
          <CardContent className="grid gap-2">
            {ds.blockers.length ? (
              <ul className="grid gap-1 text-sm" aria-label="Before approving">
                {ds.blockers.map((b) => <li key={b} className="flex items-start gap-1.5"><CircleHelp className="mt-0.5 size-4 text-warning" aria-hidden="true" />{b}</li>)}
              </ul>
            ) : <p className="text-sm text-primary">Ready to approve.</p>}
            {can("discharge:approve") ? (
              <Button className="w-fit" disabled={ds.blockers.length > 0 || busy} onClick={() => setConfirm(true)}>
                <Check aria-hidden="true" /> Approve &amp; sign
              </Button>
            ) : null}
          </CardContent>
        </Card>
      ) : null}

      <Dialog open={confirm} onOpenChange={setConfirm}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Approve this discharge summary?</DialogTitle>
            <DialogDescription>
              You confirm you reviewed every section against the record. Your signature is added and the approved
              summary cannot be edited; later changes are made as an amendment.
            </DialogDescription>
          </DialogHeader>
          {ds.ai_meta?.is_mock ? <p className="text-sm text-destructive">This draft was produced by a development mock, not real AI.</p> : null}
          <DialogFooter>
            <Button variant="outline" onClick={() => setConfirm(false)}>Cancel</Button>
            <Button onClick={() => approve.mutate()} disabled={approve.isPending}>{approve.isPending ? "Approving…" : "Approve summary"}</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

function SectionCard({ number, title, record, items, editable, busy, onSave }: {
  number: number; title: string; record: boolean; items: DItem[]; editable: boolean; busy: boolean;
  onSave: (items: { id?: string | null; text: string }[]) => void;
}) {
  const [editing, setEditing] = useState<string | null>(null);
  const [text, setText] = useState("");
  const current = items.map((i) => ({ id: i.id, text: i.text }));

  function commit(next: { id?: string | null; text: string }[]) {
    onSave(next);
    setEditing(null);
    setText("");
  }

  return (
    <li className="rounded-lg border bg-background p-3" data-testid={`ds-section-${number}`}>
      <div className="mb-1 flex items-center justify-between gap-2">
        <h3 className="text-sm font-semibold text-primary">{number}. {title}</h3>
        {record ? <Badge variant="outline" className="text-[10px]"><Lock aria-hidden="true" /> From the record</Badge> : null}
      </div>
      {items.length === 0 ? <p className="text-xs text-muted-foreground">Not documented</p> : (
        <ul className="grid gap-1.5">
          {items.map((item, idx) => (
            <li key={item.id} className="group rounded-md p-1.5 hover:bg-muted/60">
              {editing === item.id ? (
                <EditRow initial={item.text} onCancel={() => setEditing(null)}
                  onSave={(t) => commit(current.map((c, i) => (i === idx ? { ...c, text: t } : c)))} />
              ) : (
                <div className="flex items-start justify-between gap-2">
                  <div className="text-sm">
                    {item.text}
                    <span className="mt-0.5 flex flex-wrap gap-1">
                      {(item.sources ?? []).map((s) => <Badge key={`${s.type}-${s.id}`} variant="outline" className="text-[10px]">{s.label}</Badge>)}
                      {item.origin === "doctor" ? <Badge variant="outline" className="text-[10px]">Doctor-written</Badge> : null}
                      {item.edited_by_doctor ? <Badge variant="outline" className="text-[10px]">Edited</Badge> : null}
                    </span>
                  </div>
                  {editable ? (
                    <span className="flex shrink-0 gap-0.5 opacity-60 group-hover:opacity-100">
                      <Button size="icon-xs" variant="ghost" aria-label={`Edit ${title} item`} onClick={() => setEditing(item.id)}><Pencil aria-hidden="true" /></Button>
                      <Button size="icon-xs" variant="ghost" aria-label={`Remove ${title} item`} disabled={busy}
                        onClick={() => commit(current.filter((_, i) => i !== idx))}><Trash2 aria-hidden="true" /></Button>
                    </span>
                  ) : null}
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
      {editable ? (
        editing === "new" ? (
          <EditRow initial={text} onCancel={() => setEditing(null)} onSave={(t) => commit([...current, { text: t }])} />
        ) : (
          <Button size="xs" variant="ghost" className="mt-1" onClick={() => setEditing("new")}><Plus aria-hidden="true" /> Add to {title.toLowerCase()}</Button>
        )
      ) : null}
    </li>
  );
}

function EditRow({ initial, onSave, onCancel }: { initial: string; onSave: (t: string) => void; onCancel: () => void }) {
  const [value, setValue] = useState(initial);
  return (
    <div className="grid gap-1.5">
      <Textarea aria-label="Item text" rows={2} value={value} onChange={(e) => setValue(e.target.value)} autoFocus />
      <div className="flex justify-end gap-1">
        <Button size="sm" variant="ghost" onClick={onCancel}><X aria-hidden="true" /> Cancel</Button>
        <Button size="sm" disabled={!value.trim()} onClick={() => onSave(value.trim())}><Check aria-hidden="true" /> Done</Button>
      </div>
    </div>
  );
}
