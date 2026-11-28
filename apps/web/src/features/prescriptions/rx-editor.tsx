"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  CircleHelp,
  FileDown,
  Loader2,
  Mic,
  Pencil,
  Plus,
  ShieldAlert,
  Square,
  Trash2,
  X,
} from "lucide-react";
import { useRef, useState } from "react";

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
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import { api, ApiError, authorizedFetch, errorMessage, unwrap, type Schemas } from "@/lib/api/client";
import { useAuth } from "@/lib/auth/auth-provider";
import { downloadFile } from "@/lib/download";
import { cn } from "@/lib/utils";
import { SyncBadge } from "@/features/integrations/sync-badge";

type Rx = Schemas["RxOut"];
type Item = Schemas["RxItem"];
type ItemEdit = Schemas["ItemEdit"];

const STATUS: Record<string, { label: string; className: string }> = {
  needs_clarification: { label: "Needs your answer", className: "border-warning text-warning" },
  unverified: { label: "Not verified", className: "border-slate-400 text-slate-700" },
  verified: { label: "Verified", className: "border-primary bg-primary text-primary-foreground" },
};

export function itemTitle(i: Item): string {
  const name = i.generic_name ?? i.medicine_name_text;
  const parts = [name, i.strength, i.dosage_form].filter(Boolean).join(" ");
  return i.brand_name ? `${parts} (${i.brand_name})` : parts;
}

export function directions(i: Item): string {
  const parts: string[] = [];
  if (i.dose_value != null && i.dose_unit) parts.push(`${i.dose_value} ${i.dose_unit}${i.dose_value > 1 ? "s" : ""}`);
  if (i.frequency_code) {
    parts.push(i.frequency_text && i.frequency_text.toLowerCase() !== i.frequency_code.toLowerCase() ? `${i.frequency_code} (${i.frequency_text})` : i.frequency_code);
  }
  if (i.route && i.route !== "oral") parts.push(i.route);
  if (i.instructions) parts.push(i.instructions);
  if (i.duration_unit === "ongoing") parts.push("continue");
  else if (i.duration_value != null && i.duration_unit) parts.push(`${i.duration_value} ${i.duration_unit}`);
  return parts.join(" · ") || "No directions yet";
}

export function useRx(rxId: string) {
  return useQuery({
    queryKey: ["prescription", rxId],
    queryFn: () => unwrap(api.GET("/api/v1/prescriptions/{rx_id}", { params: { path: { rx_id: rxId } } })),
  });
}

export function RxEditor({ rxId }: { rxId: string }) {
  const qc = useQueryClient();
  const { can } = useAuth();
  const q = useRx(rxId);
  const [error, setError] = useState<string | null>(null);
  const [confirmSign, setConfirmSign] = useState(false);
  const rx = q.data;

  const done = (next: Rx) => {
    qc.setQueryData(["prescription", rxId], next);
    void qc.invalidateQueries({ queryKey: ["prescriptions"] });
    setError(null);
  };
  const onError = (err: unknown) => setError(errorMessage(err));
  const ifMatch = () => ({ "If-Match": `"${rx?.current_version ?? 0}"` });
  const path = { rx_id: rxId };

  const dictate = useMutation({
    mutationFn: (text: string) =>
      unwrap(api.POST("/api/v1/prescriptions/{rx_id}/dictation", { params: { path, header: ifMatch() }, body: { text, language: "en" } })),
    onSuccess: done, onError,
  });
  const dictateAudio = useMutation({
    mutationFn: async (audio: Blob) => {
      const form = new FormData();
      form.append("file", audio, "dictation.webm");
      form.append("language", "en");
      const res = await authorizedFetch(`/api/v1/prescriptions/${rxId}/dictation/audio`, {
        method: "POST", body: form, headers: ifMatch(),
      });
      if (!res.ok) throw new ApiError(await res.json());
      return (await res.json()) as Rx;
    },
    onSuccess: done, onError,
  });
  const edit = useMutation({
    mutationFn: (body: Schemas["RxUpdate"]) =>
      unwrap(api.PUT("/api/v1/prescriptions/{rx_id}", { params: { path, header: ifMatch() }, body })),
    onSuccess: done, onError,
  });
  const resolve = useMutation({
    mutationFn: (v: { item: string; clarification: string; option: number }) =>
      unwrap(api.POST("/api/v1/prescriptions/{rx_id}/items/{item_id}/clarifications/{clarification_id}/resolve", {
        params: { path: { ...path, item_id: v.item, clarification_id: v.clarification }, header: ifMatch() },
        body: { option_index: v.option },
      })),
    onSuccess: done, onError,
  });
  const verify = useMutation({
    mutationFn: (item: string) =>
      unwrap(api.POST("/api/v1/prescriptions/{rx_id}/items/{item_id}/verify", {
        params: { path: { ...path, item_id: item }, header: ifMatch() },
      })),
    onSuccess: done, onError,
  });
  const acknowledge = useMutation({
    mutationFn: (v: { item: string; warning: string; reason: string }) =>
      unwrap(api.POST("/api/v1/prescriptions/{rx_id}/items/{item_id}/warnings/{warning_id}/acknowledge", {
        params: { path: { ...path, item_id: v.item, warning_id: v.warning }, header: ifMatch() },
        body: { reason: v.reason },
      })),
    onSuccess: done, onError,
  });
  const approve = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/prescriptions/{rx_id}/approve", { params: { path, header: ifMatch() } })),
    onSuccess: (r) => { done(r); setConfirmSign(false); void qc.invalidateQueries({ queryKey: ["documents"] }); },
    onError,
  });
  const amend = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/prescriptions/{rx_id}/amend", { params: { path } })),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["prescriptions"] }), onError,
  });

  if (q.isPending) return <Card><CardContent className="py-8 text-center text-sm text-muted-foreground">Loading prescription…</CardContent></Card>;
  if (q.isError || !rx) return <Alert variant="destructive"><AlertDescription>{errorMessage(q.error)}</AlertDescription></Alert>;

  const isDraft = rx.status === "draft";
  const editable = isDraft && can("rx:draft");
  const signer = isDraft && can("rx:sign");
  const busy = [dictate, dictateAudio, edit, resolve, verify, acknowledge, approve].some((m) => m.isPending);
  const items = rx.content.items ?? [];
  const check = rx.content.interaction_check;

  return (
    <div className="grid gap-3" data-testid="rx-editor">
      <Card size="sm">
        <CardContent className="flex flex-wrap items-center gap-2">
          <Badge variant={rx.status === "approved" ? "default" : "secondary"} data-testid="rx-status">
            {rx.status === "approved" ? <CheckCircle2 aria-hidden="true" /> : null}{rx.status === "approved" ? "signed" : rx.status}
          </Badge>
          <span className="text-xs text-muted-foreground">Version {rx.current_version}</span>
          {rx.status === "approved" ? <SyncBadge resourceType="prescription" resourceId={rx.id} /> : null}
          {rx.ai_meta?.is_mock ? <Badge variant="outline">AI: development mock</Badge> : null}
          <div className="ml-auto flex flex-wrap gap-1.5">
            <Button size="sm" variant="outline" onClick={() => void downloadFile(`/api/v1/prescriptions/${rxId}/pdf`,
              `prescription-v${rx.current_version}.pdf`).catch(onError)}>
              <FileDown aria-hidden="true" /> {isDraft ? "Draft PDF" : "PDF"}
            </Button>
            {isDraft ? <TemplateMenu rx={rx} onApplied={done} onError={onError} ifMatch={ifMatch} /> : null}
            {rx.status === "approved" && can("rx:sign") ? (
              <Button size="sm" variant="outline" onClick={() => amend.mutate()} disabled={amend.isPending}>Amend</Button>
            ) : null}
          </div>
        </CardContent>
      </Card>

      {error ? <Alert variant="destructive"><AlertDescription>{error}</AlertDescription></Alert> : null}

      {editable ? <DictationBox busy={busy} onText={(t) => dictate.mutate(t)} onAudio={(b) => dictateAudio.mutate(b)}
        pending={dictate.isPending || dictateAudio.isPending} /> : null}

      {check ? (
        <Alert className={check.status === "unavailable" ? "border-warning/60 bg-warning/5" : undefined} data-testid="interaction-check">
          <ShieldAlert className="text-warning" aria-hidden="true" />
          <AlertTitle>{check.status === "unavailable" ? "Interaction check unavailable" : "Interaction check"}</AlertTitle>
          <AlertDescription>{check.message}</AlertDescription>
        </Alert>
      ) : null}

      {items.length === 0 ? (
        <p className="text-sm text-muted-foreground">No medicines yet. Dictate or type the prescription above.</p>
      ) : (
        <ol className="grid gap-2">
          {items.map((item) => (
            <ItemCard key={item.id} item={item} editable={editable} signer={signer} busy={busy}
              onResolve={(c, o) => resolve.mutate({ item: item.id, clarification: c, option: o })}
              onVerify={() => verify.mutate(item.id)}
              onAcknowledge={(w, reason) => acknowledge.mutate({ item: item.id, warning: w, reason })}
              onEdit={(e) => edit.mutate({ items: [{ ...e, id: item.id }] })}
              onDelete={() => edit.mutate({ items: [{ id: item.id, delete: true }] })} />
          ))}
        </ol>
      )}

      {editable ? <AddItem busy={busy} onAdd={(name) => edit.mutate({ items: [{ medicine_name_text: name, delete: false }] })} /> : null}

      <Instructions key={rx.current_version} rx={rx} editable={editable} busy={busy} onSave={(body) => edit.mutate(body)} />

      {isDraft ? (
        <Card size="sm" data-testid="rx-sign">
          <CardContent className="grid gap-2">
            {rx.summary.blockers.length ? (
              <ul className="grid gap-1 text-sm" aria-label="Before signing">
                {rx.summary.blockers.map((b) => (
                  <li key={b} className="flex items-start gap-1.5"><CircleHelp className="mt-0.5 size-4 text-warning" aria-hidden="true" />{b}</li>
                ))}
              </ul>
            ) : <p className="text-sm text-primary">Everything is verified. Ready to sign.</p>}
            {signer ? (
              <Button className="w-fit" disabled={!rx.summary.can_approve || busy} onClick={() => setConfirmSign(true)}>
                <Check aria-hidden="true" /> Approve &amp; sign
              </Button>
            ) : null}
          </CardContent>
        </Card>
      ) : null}

      <Dialog open={confirmSign} onOpenChange={setConfirmSign}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Sign this prescription?</DialogTitle>
            <DialogDescription>
              Your signature and registration number are added, and the medicines are recorded in the patient&apos;s
              medication list. A signed prescription cannot be edited; changes are made as an amendment.
            </DialogDescription>
          </DialogHeader>
          <ul className="grid gap-1 text-sm">
            {items.map((i) => <li key={i.id}>{itemTitle(i)}: {directions(i)}</li>)}
            {rx.ai_meta?.is_mock ? <li className="text-destructive">The dictation was parsed by a development mock, not real AI.</li> : null}
          </ul>
          <DialogFooter>
            <Button variant="outline" onClick={() => setConfirmSign(false)}>Cancel</Button>
            <Button onClick={() => approve.mutate()} disabled={approve.isPending}>{approve.isPending ? "Signing…" : "Sign prescription"}</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

export function DictationBox({
  busy, pending, onText, onAudio,
  title = "Dictate the prescription",
  label = "Prescription dictation",
  placeholder = "e.g. Paracetamol 650 mg, one tablet twice daily after food for three days",
  submitLabel = "Add to prescription",
  hint = "Nothing is guessed: anything unclear comes back as a question.",
}: {
  busy: boolean; pending: boolean; onText: (t: string) => void; onAudio: (b: Blob) => void;
  title?: string; label?: string; placeholder?: string; submitLabel?: string; hint?: string;
}) {
  const [text, setText] = useState("");
  const [recording, setRecording] = useState(false);
  const recorder = useRef<MediaRecorder | null>(null);
  const chunks = useRef<Blob[]>([]);

  async function toggleRecording() {
    if (recording) {
      recorder.current?.stop();
      setRecording(false);
      return;
    }
    const stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
    const rec = new MediaRecorder(stream, { mimeType: "audio/webm" });
    chunks.current = [];
    rec.ondataavailable = (e) => chunks.current.push(e.data);
    rec.onstop = () => {
      stream.getTracks().forEach((t) => t.stop());
      onAudio(new Blob(chunks.current, { type: "audio/webm" }));
    };
    rec.start();
    recorder.current = rec;
    setRecording(true);
  }

  return (
    <Card size="sm">
      <CardHeader><CardTitle className="text-sm">{title}</CardTitle></CardHeader>
      <CardContent className="grid gap-2">
        <label htmlFor="dictation-text" className="sr-only">{label}</label>
        <Textarea id="dictation-text" rows={2} value={text} onChange={(e) => setText(e.target.value)} placeholder={placeholder} />
        <div className="flex flex-wrap items-center gap-2">
          <Button size="sm" disabled={busy || text.trim().length < 3} onClick={() => { onText(text.trim()); setText(""); }}>
            {pending ? <Loader2 className="animate-spin" aria-hidden="true" /> : <Plus aria-hidden="true" />} {submitLabel}
          </Button>
          <Button size="sm" variant={recording ? "destructive" : "outline"} disabled={busy && !recording}
            onClick={() => void toggleRecording()} aria-pressed={recording}>
            {recording ? <><Square aria-hidden="true" /> Stop dictation</> : <><Mic aria-hidden="true" /> Dictate by voice</>}
          </Button>
          {recording ? <span role="status" className="text-xs font-medium text-destructive">● Recording</span> : null}
          <span className="text-xs text-muted-foreground">{hint}</span>
        </div>
      </CardContent>
    </Card>
  );
}

function ItemCard({ item, editable, signer, busy, onResolve, onVerify, onAcknowledge, onEdit, onDelete }: {
  item: Item; editable: boolean; signer: boolean; busy: boolean;
  onResolve: (clarification: string, option: number) => void; onVerify: () => void;
  onAcknowledge: (warning: string, reason: string) => void; onEdit: (e: ItemEdit) => void; onDelete: () => void;
}) {
  const [editing, setEditing] = useState(false);
  const [overriding, setOverriding] = useState<string | null>(null);
  const open = (item.clarifications ?? []).filter((c) => c.status === "open");
  const hard = (item.warnings ?? []).filter((w) => w.severity === "hard");
  const status = STATUS[item.item_status ?? "unverified"] ?? STATUS.unverified!;

  return (
    <li className="rounded-lg border bg-background p-3" data-testid="rx-item">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="grid gap-0.5">
          <span className="font-medium" data-testid="rx-item-title">{itemTitle(item)}</span>
          <span className="text-sm" data-testid="rx-item-directions">{directions(item)}</span>
          <span className="text-xs text-muted-foreground">
            Dictated as “{item.source_quote ?? item.medicine_name_text}”
            {item.quantity != null ? ` · Qty ${item.quantity}` : ""}
          </span>
        </div>
        <div className="flex flex-wrap items-center gap-1">
          <Badge variant="outline" className={cn("text-[11px]", status.className)} data-testid="rx-item-status">{status.label}</Badge>
          {item.catalogue_unverified ? <Badge variant="outline" className="text-[11px]">Dev catalogue</Badge> : null}
        </div>
      </div>

      {item.dose_check ? (
        <p className="mt-1 text-xs text-muted-foreground">Dose: {item.dose_check.message}{item.dose_check.source ? ` (${item.dose_check.source})` : ""}</p>
      ) : null}

      {hard.map((w) => (
        <Alert key={w.id} variant={w.acknowledged ? "default" : "destructive"} className="mt-2" data-testid="rx-warning">
          <AlertTriangle aria-hidden="true" />
          <AlertTitle>{w.message}</AlertTitle>
          <AlertDescription>
            {w.detail}
            {w.acknowledged ? <span className="block">Overridden: {w.override_reason}</span> : signer ? (
              <Button size="sm" variant="outline" className="mt-1 w-fit" onClick={() => setOverriding(w.id)}>Override with reason</Button>
            ) : null}
          </AlertDescription>
        </Alert>
      ))}

      {open.map((c) => (
        <div key={c.id} className="mt-2 rounded-md border border-warning/50 bg-warning/5 p-2" data-testid="rx-clarification">
          <p className="text-sm font-medium">{c.message}</p>
          {editable && (c.options ?? []).length ? (
            <div className="mt-1.5 flex flex-wrap gap-1.5">
              {(c.options ?? []).map((o, idx) => (
                <Button key={o.label} size="sm" variant="outline" disabled={busy} onClick={() => onResolve(c.id, idx)}>{o.label}</Button>
              ))}
            </div>
          ) : editable ? <p className="text-xs text-muted-foreground">Edit the item to fill this in.</p> : null}
        </div>
      ))}

      {editing ? <ItemForm item={item} onCancel={() => setEditing(false)} onSave={(e) => { onEdit(e); setEditing(false); }} /> : null}

      {editable && !editing ? (
        <div className="mt-2 flex flex-wrap gap-1">
          <Button size="sm" variant="ghost" onClick={() => setEditing(true)}><Pencil aria-hidden="true" /> Edit</Button>
          <Button size="sm" variant="ghost" onClick={onDelete} disabled={busy}><Trash2 aria-hidden="true" /> Remove</Button>
          {signer && item.item_status !== "verified" ? (
            <Button size="sm" variant="secondary" onClick={onVerify} disabled={busy || open.length > 0}
              title={open.length ? "Answer the questions first" : undefined}>
              <Check aria-hidden="true" /> Verify
            </Button>
          ) : null}
        </div>
      ) : null}

      <OverrideDialog open={overriding !== null} onOpenChange={(o) => !o && setOverriding(null)}
        onConfirm={(reason) => { if (overriding) onAcknowledge(overriding, reason); setOverriding(null); }} />
    </li>
  );
}

const DOSE_UNITS = ["tablet", "capsule", "mL", "puff", "drop", "sachet", "teaspoon"];
const DURATION_UNITS = ["days", "weeks", "months", "ongoing"];

function ItemForm({ item, onSave, onCancel }: { item: Item; onSave: (e: ItemEdit) => void; onCancel: () => void }) {
  const [strength, setStrength] = useState(item.strength ?? "");
  const [doseValue, setDoseValue] = useState(item.dose_value?.toString() ?? "");
  const [doseUnit, setDoseUnit] = useState(item.dose_unit ?? "tablet");
  const [frequency, setFrequency] = useState(item.frequency_text ?? item.frequency_code ?? "");
  const [durationValue, setDurationValue] = useState(item.duration_value?.toString() ?? "");
  const [durationUnit, setDurationUnit] = useState(item.duration_unit ?? "days");
  const [instructions, setInstructions] = useState(item.instructions ?? "");
  const id = item.id;

  function save() {
    const edit: ItemEdit = { delete: false };
    if (strength !== (item.strength ?? "")) edit.strength = strength || null;
    if (doseValue !== (item.dose_value?.toString() ?? "") || doseUnit !== item.dose_unit) {
      edit.dose_value = doseValue ? Number(doseValue) : null;
      edit.dose_unit = doseValue ? doseUnit : null;
    }
    if (frequency !== (item.frequency_text ?? item.frequency_code ?? "")) edit.frequency_text = frequency || null;
    if (durationValue !== (item.duration_value?.toString() ?? "") || durationUnit !== item.duration_unit) {
      edit.duration_unit = durationUnit === "ongoing" || durationValue ? durationUnit : null;
      edit.duration_value = durationUnit === "ongoing" || !durationValue ? null : Number(durationValue);
    }
    if (instructions !== (item.instructions ?? "")) edit.instructions = instructions || null;
    onSave(edit);
  }

  return (
    <div className="mt-2 grid gap-2 rounded-md border p-2 sm:grid-cols-6" data-testid="rx-item-form">
      <label className="grid gap-1 text-xs sm:col-span-2">Strength
        <Input id={`${id}-strength`} value={strength} onChange={(e) => setStrength(e.target.value)} placeholder="650 mg" />
      </label>
      <label className="grid gap-1 text-xs">Dose
        <Input id={`${id}-dose`} inputMode="decimal" value={doseValue} onChange={(e) => setDoseValue(e.target.value)} placeholder="1" />
      </label>
      <label className="grid gap-1 text-xs">Unit
        <NativeSelect value={doseUnit} onChange={(e) => setDoseUnit(e.target.value)}>
          {DOSE_UNITS.map((u) => <option key={u} value={u}>{u}</option>)}
        </NativeSelect>
      </label>
      <label className="grid gap-1 text-xs sm:col-span-2">Frequency
        <Input value={frequency} onChange={(e) => setFrequency(e.target.value)} placeholder="BD, 1-0-1, twice daily" />
      </label>
      <label className="grid gap-1 text-xs">Duration
        <Input inputMode="numeric" value={durationValue} onChange={(e) => setDurationValue(e.target.value)} placeholder="5"
          disabled={durationUnit === "ongoing"} aria-label="Duration" />
      </label>
      <label className="grid gap-1 text-xs">Duration unit
        <NativeSelect value={durationUnit} onChange={(e) => setDurationUnit(e.target.value)}>
          {DURATION_UNITS.map((u) => <option key={u} value={u}>{u}</option>)}
        </NativeSelect>
      </label>
      <label className="grid gap-1 text-xs sm:col-span-2">Food
        <NativeSelect value={instructions} onChange={(e) => setInstructions(e.target.value)}>
          <option value="">Not specified</option>
          <option value="after food">After food</option>
          <option value="before food">Before food</option>
          <option value="with food">With food</option>
        </NativeSelect>
      </label>
      <div className="flex items-end justify-end gap-1 sm:col-span-6">
        <Button size="sm" variant="ghost" onClick={onCancel}><X aria-hidden="true" /> Cancel</Button>
        <Button size="sm" onClick={save}><Check aria-hidden="true" /> Save item</Button>
      </div>
    </div>
  );
}

function OverrideDialog({ open, onOpenChange, onConfirm }: {
  open: boolean; onOpenChange: (o: boolean) => void; onConfirm: (reason: string) => void;
}) {
  const [reason, setReason] = useState("");
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Override this safety warning</DialogTitle>
          <DialogDescription>Record why it is safe to prescribe anyway. The override is audited.</DialogDescription>
        </DialogHeader>
        <label htmlFor="override-reason" className="text-sm font-medium">Reason</label>
        <Textarea id="override-reason" rows={3} value={reason} onChange={(e) => setReason(e.target.value)} />
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>Cancel</Button>
          <Button variant="destructive" disabled={reason.trim().length < 5} onClick={() => { onConfirm(reason.trim()); setReason(""); }}>
            Override
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function AddItem({ busy, onAdd }: { busy: boolean; onAdd: (name: string) => void }) {
  const [name, setName] = useState("");
  return (
    <div className="flex flex-wrap items-end gap-2">
      <label className="grid gap-1 text-xs">Add a medicine by name
        <Input value={name} onChange={(e) => setName(e.target.value)} className="w-64" placeholder="e.g. Cetirizine" />
      </label>
      <Button size="sm" variant="outline" disabled={busy || name.trim().length < 2} onClick={() => { onAdd(name.trim()); setName(""); }}>
        <Plus aria-hidden="true" /> Add
      </Button>
    </div>
  );
}

function Instructions({ rx, editable, busy, onSave }: {
  rx: Rx; editable: boolean; busy: boolean; onSave: (b: Schemas["RxUpdate"]) => void;
}) {
  const [diagnosis, setDiagnosis] = useState(rx.content.diagnosis_text ?? "");
  const [general, setGeneral] = useState(rx.content.general_instructions ?? "");
  const [followUp, setFollowUp] = useState(rx.content.follow_up_text ?? "");
  const dirty = diagnosis !== (rx.content.diagnosis_text ?? "") || general !== (rx.content.general_instructions ?? "")
    || followUp !== (rx.content.follow_up_text ?? "");
  if (!editable) {
    const rows = [["Diagnosis", rx.content.diagnosis_text], ["Instructions", rx.content.general_instructions], ["Follow-up", rx.content.follow_up_text]];
    return rows.some(([, v]) => v) ? (
      <dl className="grid gap-1 text-sm">{rows.filter(([, v]) => v).map(([k, v]) => <div key={k}><dt className="font-medium">{k}</dt><dd>{v}</dd></div>)}</dl>
    ) : null;
  }
  return (
    <div className="grid gap-2 sm:grid-cols-3">
      <label className="grid gap-1 text-xs">Diagnosis<Input value={diagnosis} onChange={(e) => setDiagnosis(e.target.value)} /></label>
      <label className="grid gap-1 text-xs">Instructions<Input value={general} onChange={(e) => setGeneral(e.target.value)} /></label>
      <label className="grid gap-1 text-xs">Follow-up<Input value={followUp} onChange={(e) => setFollowUp(e.target.value)} /></label>
      {dirty ? (
        <Button size="sm" variant="secondary" className="w-fit" disabled={busy}
          onClick={() => onSave({ diagnosis_text: diagnosis, general_instructions: general, follow_up_text: followUp })}>
          Save details
        </Button>
      ) : null}
    </div>
  );
}

function TemplateMenu({ rx, onApplied, onError, ifMatch }: {
  rx: Rx; onApplied: (r: Rx) => void; onError: (e: unknown) => void; ifMatch: () => Record<string, string>;
}) {
  const qc = useQueryClient();
  const [naming, setNaming] = useState(false);
  const [name, setName] = useState("");
  const templates = useQuery({ queryKey: ["rx-templates"], queryFn: () => unwrap(api.GET("/api/v1/prescriptions/templates")) });
  const save = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/prescriptions/templates", { body: { name, prescription_id: rx.id, shared: false } })),
    onSuccess: () => { setNaming(false); setName(""); void qc.invalidateQueries({ queryKey: ["rx-templates"] }); },
    onError,
  });
  const apply = useMutation({
    mutationFn: (id: string) => unwrap(api.POST("/api/v1/prescriptions/{rx_id}/apply-template/{template_id}", {
      params: { path: { rx_id: rx.id, template_id: id }, header: ifMatch() },
    })),
    onSuccess: onApplied, onError,
  });
  return (
    <>
      {(templates.data ?? []).length ? (
        <NativeSelect aria-label="Apply a template" className="h-8 w-44" value=""
          onChange={(e) => e.target.value && apply.mutate(e.target.value)}>
          <option value="">Apply template…</option>
          {(templates.data ?? []).map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
        </NativeSelect>
      ) : null}
      {(rx.content.items ?? []).length ? (
        naming ? (
          <span className="flex items-center gap-1">
            <Input aria-label="Template name" className="h-8 w-40" value={name} onChange={(e) => setName(e.target.value)} />
            <Button size="sm" disabled={name.trim().length < 2 || save.isPending} onClick={() => save.mutate()}>Save</Button>
          </span>
        ) : <Button size="sm" variant="ghost" onClick={() => setNaming(true)}>Save as template</Button>
      ) : null}
    </>
  );
}
