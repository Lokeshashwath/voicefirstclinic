"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Copy, Trash2 } from "lucide-react";
import { useState } from "react";

import { ErrorState } from "@/components/page-header";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { NativeSelect } from "@/components/ui/native-select";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { api, authorizedFetch, errorMessage, type Schemas, unwrap } from "@/lib/api/client";
import { useAuth } from "@/lib/auth/auth-provider";

const when = (v: string | null | undefined) => (v ? new Date(v).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" }) : "—");

// --- privacy: deletion requests, policy, retention -------------------------------------------------------------

export function PrivacyAdmin() {
  const qc = useQueryClient();
  const { user } = useAuth();
  const settings = useQuery({ queryKey: ["privacy-settings"], queryFn: () => unwrap(api.GET("/api/v1/privacy/settings")) });
  const requests = useQuery({ queryKey: ["deletion-requests"], queryFn: () => unwrap(api.GET("/api/v1/privacy/deletion-requests")) });
  const [form, setForm] = useState<Schemas["PrivacySettings"] | null>(null);
  const current = form ?? settings.data ?? null;
  const save = useMutation({
    mutationFn: (body: Schemas["PrivacySettings"]) => unwrap(api.PUT("/api/v1/privacy/settings", { body })),
    onSuccess: (d) => { setForm(null); qc.setQueryData(["privacy-settings"], d); },
  });
  const run = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/privacy/retention/run")),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["privacy-settings"] }),
  });
  const decide = useMutation({
    mutationFn: async (v: { id: string; approve: boolean }) => v.approve
      ? unwrap(api.POST("/api/v1/privacy/deletion-requests/{rid}/approve", { params: { path: { rid: v.id } } }))
      : unwrap(api.POST("/api/v1/privacy/deletion-requests/{rid}/reject", { params: { path: { rid: v.id } }, body: { reason: "Declined after review" } })),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["deletion-requests"] }),
  });
  if (settings.isPending) return <Skeleton className="h-32" />;
  if (settings.isError || !current) return <ErrorState message={errorMessage(settings.error)} />;
  const gc = current.grievance_contact ?? { name: "", email: "", phone: null };
  const set = (patch: Partial<Schemas["PrivacySettings"]>) => setForm({ ...current, ...patch });
  return (
    <div className="grid gap-6">
      <section className="grid gap-2" aria-label="Deletion requests">
        <h3 className="text-sm font-semibold">Deletion requests</h3>
        <p className="text-xs text-muted-foreground">Raised from a patient&apos;s profile. A different administrator approves; a legal hold blocks it. Signed clinical documents are kept as the law requires.</p>
        {decide.isError ? <Alert variant="destructive"><AlertDescription>{errorMessage(decide.error)}</AlertDescription></Alert> : null}
        {(requests.data ?? []).length === 0 ? <p className="text-sm text-muted-foreground">None.</p> : (
          <Table data-testid="deletion-requests">
            <TableHeader><TableRow><TableHead>Requested</TableHead><TableHead>What</TableHead><TableHead>Reason</TableHead><TableHead>Status</TableHead><TableHead /></TableRow></TableHeader>
            <TableBody>
              {(requests.data ?? []).map((r) => (
                <TableRow key={r.id}>
                  <TableCell>{when(r.created_at)}</TableCell>
                  <TableCell className="text-xs">{Object.entries(r.scope).filter(([, v]) => v).map(([k]) => k).join(", ")}</TableCell>
                  <TableCell className="max-w-xs text-xs">{r.reason}</TableCell>
                  <TableCell>
                    <Badge variant={r.status === "executed" ? "secondary" : r.status === "rejected" ? "outline" : "default"}>{r.status}</Badge>
                    {r.certificate ? <div className="font-mono text-[10px] text-muted-foreground" title="Certificate SHA-256">{String(r.certificate.sha256).slice(0, 16)}…</div> : null}
                  </TableCell>
                  <TableCell className="whitespace-nowrap">
                    {r.status === "requested" && r.requested_by !== user?.id ? (
                      <>
                        <Button size="xs" variant="destructive" onClick={() => decide.mutate({ id: r.id, approve: true })}>Approve and delete</Button>{" "}
                        <Button size="xs" variant="outline" onClick={() => decide.mutate({ id: r.id, approve: false })}>Reject</Button>
                      </>
                    ) : r.status === "requested" ? <span className="text-xs text-muted-foreground">Needs another administrator</span> : null}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </section>

      <form className="grid gap-3 sm:grid-cols-2" onSubmit={(e) => { e.preventDefault(); save.mutate(current); }} aria-label="Privacy settings">
        <h3 className="text-sm font-semibold sm:col-span-2">Grievance officer (shown in patient data exports)</h3>
        <div className="grid gap-1"><Label htmlFor="g-name">Name</Label><Input id="g-name" value={gc.name} onChange={(e) => set({ grievance_contact: { ...gc, name: e.target.value } })} /></div>
        <div className="grid gap-1"><Label htmlFor="g-email">Email</Label><Input id="g-email" type="email" value={gc.email} onChange={(e) => set({ grievance_contact: { ...gc, email: e.target.value } })} /></div>
        <h3 className="text-sm font-semibold sm:col-span-2">Security and retention</h3>
        <label className="flex items-center gap-2 text-sm sm:col-span-2">
          <input type="checkbox" checked={current.require_mfa_for_approvers} onChange={(e) => set({ require_mfa_for_approvers: e.target.checked })} />
          Require two-factor authentication for everyone who approves or signs
        </label>
        <div className="grid gap-1"><Label htmlFor="r-audio">Keep audio for (days, 0 = never stored)</Label><Input id="r-audio" type="number" min={0} max={3650} value={current.audio_retention_days} onChange={(e) => set({ audio_retention_days: Number(e.target.value) })} /></div>
        <div className="grid gap-1"><Label htmlFor="r-staged">Keep reviewed EHR imports for (days)</Label><Input id="r-staged" type="number" min={1} max={3650} value={current.staged_records_retention_days} onChange={(e) => set({ staged_records_retention_days: Number(e.target.value) })} /></div>
        {save.isError ? <Alert variant="destructive" className="sm:col-span-2"><AlertDescription>{errorMessage(save.error)}</AlertDescription></Alert> : null}
        <div className="flex gap-2 sm:col-span-2">
          <Button type="submit" disabled={!form || save.isPending}>Save</Button>
          <Button type="button" variant="outline" onClick={() => run.mutate()} disabled={run.isPending}>Run retention now</Button>
        </div>
      </form>
      <section aria-label="Retention reports" className="grid gap-1">
        <h3 className="text-sm font-semibold">Recent retention runs</h3>
        {(settings.data?.retention_reports ?? []).length === 0 ? <p className="text-sm text-muted-foreground">None yet.</p> : (
          <ul className="grid gap-1 text-sm">
            {(settings.data?.retention_reports ?? []).map((r, i) => (
              <li key={i}>{when(r.at)} · {r.trigger} · {Object.entries(r.counts).map(([k, v]) => `${k.replaceAll("_", " ")}: ${String(v)}`).join(", ")}</li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}

// --- branding -----------------------------------------------------------------------------------------------

export function BrandingAdmin() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["branding"], queryFn: () => unwrap(api.GET("/api/v1/branding")) });
  const [name, setName] = useState<string | null>(null);
  const [color, setColor] = useState<string | null>(null);
  const [domain, setDomain] = useState<string | null>(null);
  const save = useMutation({
    mutationFn: () => unwrap(api.PUT("/api/v1/admin/branding", { body: {
      ...(name !== null ? { display_name: name } : {}), ...(color !== null ? { primary_color: color || null } : {}),
      ...(domain !== null ? { custom_domain: domain || null } : {}),
    } })),
    onSuccess: (d) => { qc.setQueryData(["branding"], d); setName(null); setColor(null); setDomain(null); },
  });
  const logo = useMutation({
    mutationFn: async (file: File) => {
      const fd = new FormData();
      fd.append("file", file);
      const r = await authorizedFetch("/api/v1/admin/branding/logo", { method: "PUT", body: fd });
      if (!r.ok) throw new Error(((await r.json()) as { detail?: string }).detail ?? "Upload failed");
      return (await r.json()) as Schemas["BrandingOut"];
    },
    onSuccess: (d) => qc.setQueryData(["branding"], d),
  });
  if (q.isPending) return <Skeleton className="h-24" />;
  if (q.isError) return <ErrorState message={errorMessage(q.error)} />;
  const b = q.data;
  if (!b.enabled) return <p className="text-sm text-muted-foreground">Branding is not included in your plan.</p>;
  return (
    <form className="grid max-w-xl gap-3" onSubmit={(e) => { e.preventDefault(); save.mutate(); }} aria-label="Branding">
      <div className="grid gap-1"><Label htmlFor="b-name">Name on documents</Label><Input id="b-name" value={name ?? b.display_name} onChange={(e) => setName(e.target.value)} /></div>
      <div className="grid gap-1">
        <Label htmlFor="b-color">Primary colour</Label>
        <div className="flex items-center gap-2">
          <Input id="b-color" value={color ?? b.primary_color ?? ""} onChange={(e) => setColor(e.target.value)} placeholder="#1D4ED8" className="max-w-40 font-mono" />
          {(color ?? b.primary_color) ? <span className="size-6 rounded border" style={{ background: color ?? b.primary_color ?? undefined }} aria-hidden="true" /> : null}
          {b.contrast_ratio ? <span className="text-xs text-muted-foreground">contrast {b.contrast_ratio}:1</span> : null}
        </div>
        <p className="text-xs text-muted-foreground">Must be dark enough to read on white (at least 4.5:1).</p>
      </div>
      <div className="grid gap-1"><Label htmlFor="b-domain">Custom domain</Label><Input id="b-domain" value={domain ?? b.custom_domain ?? ""} onChange={(e) => setDomain(e.target.value)} placeholder="copilot.example-hospital.in" /></div>
      <div className="grid gap-1">
        <Label htmlFor="b-logo">Logo (PNG or JPEG, up to 300 KB)</Label>
        <input id="b-logo" type="file" accept="image/png,image/jpeg" onChange={(e) => { const f = e.target.files?.[0]; if (f) logo.mutate(f); }} />
        {b.has_logo ? <span className="text-xs text-muted-foreground">A logo is on file; it prints on PDFs.</span> : null}
      </div>
      {save.isError || logo.isError ? <Alert variant="destructive"><AlertDescription>{save.error ? errorMessage(save.error) : String((logo.error as Error).message)}</AlertDescription></Alert> : null}
      <div><Button type="submit" disabled={save.isPending || (name === null && color === null && domain === null)}>Save branding</Button></div>
    </form>
  );
}

// --- API clients ----------------------------------------------------------------------------------------------

const SCOPES = [
  { key: "patient:read", label: "Read patients and records" },
  { key: "patient:write", label: "Register patients" },
  { key: "document:read", label: "Read approved documents" },
];

export function ApiClients() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["api-clients"], queryFn: () => unwrap(api.GET("/api/v1/admin/api-clients")) });
  const [name, setName] = useState("");
  const [scopes, setScopes] = useState<Set<string>>(new Set(["patient:read"]));
  const [limit, setLimit] = useState(120);
  const [secret, setSecret] = useState<{ id: string; secret: string } | null>(null);
  const refresh = () => void qc.invalidateQueries({ queryKey: ["api-clients"] });
  const create = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/admin/api-clients", { body: { name, scopes: [...scopes], rate_limit_per_minute: limit } })),
    onSuccess: (c) => { setSecret({ id: c.client_id, secret: c.client_secret }); setName(""); refresh(); },
  });
  const rotate = useMutation({
    mutationFn: (id: string) => unwrap(api.POST("/api/v1/admin/api-clients/{cid}/rotate", { params: { path: { cid: id } } })),
    onSuccess: (c) => { setSecret({ id: c.client_id, secret: c.client_secret }); refresh(); },
  });
  const revoke = useMutation({
    mutationFn: (id: string) => unwrap(api.DELETE("/api/v1/admin/api-clients/{cid}", { params: { path: { cid: id } } })),
    onSuccess: refresh,
  });
  return (
    <div className="grid gap-4">
      {secret ? (
        <Alert data-testid="client-secret">
          <AlertDescription className="grid gap-1">
            <span className="font-medium">Give these to the partner through a secure channel. The secret is shown only now.</span>
            <span className="font-mono text-xs">client_id: {secret.id}</span>
            <span className="flex items-center gap-2 font-mono text-xs">client_secret: {secret.secret}
              <Button size="icon-xs" variant="ghost" aria-label="Copy secret" onClick={() => void navigator.clipboard.writeText(secret.secret)}><Copy aria-hidden="true" /></Button>
            </span>
          </AlertDescription>
        </Alert>
      ) : null}
      {q.isPending ? <Skeleton className="h-16" /> : q.isError ? <ErrorState message={errorMessage(q.error)} /> : q.data.length === 0 ? <p className="text-sm text-muted-foreground">No API clients.</p> : (
        <Table>
          <TableHeader><TableRow><TableHead>Name</TableHead><TableHead>Scopes</TableHead><TableHead>Limit</TableHead><TableHead>Last used</TableHead><TableHead /></TableRow></TableHeader>
          <TableBody>
            {q.data.map((c) => (
              <TableRow key={c.id}>
                <TableCell>{c.name}<div className="font-mono text-[10px] text-muted-foreground">{c.client_id}</div></TableCell>
                <TableCell className="text-xs">{c.scopes.join(", ")}</TableCell>
                <TableCell>{c.rate_limit_per_minute}/min</TableCell>
                <TableCell>{c.revoked_at ? <Badge variant="outline">Revoked</Badge> : when(c.last_used_at)}</TableCell>
                <TableCell className="whitespace-nowrap">
                  {!c.revoked_at ? <>
                    <Button size="xs" variant="outline" onClick={() => rotate.mutate(c.id)}>New secret</Button>{" "}
                    <Button size="icon-xs" variant="ghost" aria-label={`Revoke ${c.name}`} onClick={() => revoke.mutate(c.id)}><Trash2 aria-hidden="true" /></Button>
                  </> : null}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
      <form className="grid max-w-xl gap-2 rounded-md border p-3" onSubmit={(e) => { e.preventDefault(); create.mutate(); }} aria-label="New API client">
        <div className="grid gap-1"><Label htmlFor="c-name">Partner system</Label><Input id="c-name" value={name} onChange={(e) => setName(e.target.value)} placeholder="City Lab LIS" /></div>
        <fieldset className="grid gap-1">
          <legend className="text-sm">Scopes</legend>
          {SCOPES.map((s) => (
            <label key={s.key} className="flex items-center gap-2 text-sm">
              <input type="checkbox" checked={scopes.has(s.key)} onChange={(e) => { const n = new Set(scopes); if (e.target.checked) n.add(s.key); else n.delete(s.key); setScopes(n); }} />
              {s.label} <span className="text-xs text-muted-foreground">({s.key})</span>
            </label>
          ))}
        </fieldset>
        <div className="grid gap-1"><Label htmlFor="c-limit">Requests per minute</Label><Input id="c-limit" type="number" min={1} max={6000} value={limit} onChange={(e) => setLimit(Number(e.target.value))} className="max-w-32" /></div>
        {create.isError ? <Alert variant="destructive"><AlertDescription>{errorMessage(create.error)}</AlertDescription></Alert> : null}
        <div><Button type="submit" disabled={name.trim().length < 2 || scopes.size === 0}>Create client</Button></div>
        <p className="text-xs text-muted-foreground">Partners follow docs/PARTNER_API.md: OAuth client credentials at /api/v1/oauth/token.</p>
      </form>
    </div>
  );
}

// --- AI providers ----------------------------------------------------------------------------------------------

export function AiProviders() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["ai-providers"], queryFn: () => unwrap(api.GET("/api/v1/admin/ai-providers")) });
  const [rows, setRows] = useState<Schemas["ProviderSettingIn"][] | null>(null);
  const save = useMutation({
    mutationFn: (settings: Schemas["ProviderSettingIn"][]) => unwrap(api.PUT("/api/v1/admin/ai-providers", { body: { settings } })),
    onSuccess: (d) => { setRows(null); qc.setQueryData(["ai-providers"], d); },
  });
  if (q.isPending) return <Skeleton className="h-24" />;
  if (q.isError) return <ErrorState message={errorMessage(q.error)} />;
  const current = rows ?? q.data.settings.map(({ capability, language_or_task, provider, model }) => ({ capability, language_or_task, provider, model }));
  const caps = Object.keys(q.data.approved);
  return (
    <div className="grid gap-3">
      <p className="text-sm text-muted-foreground">
        Choose a provider for a capability, optionally for one language (voice and translation) or task (text AI). Only providers that passed the evaluation are offered. Leave empty to use the platform defaults.
      </p>
      <Table>
        <TableHeader><TableRow><TableHead>Capability</TableHead><TableHead>Language or task</TableHead><TableHead>Provider</TableHead><TableHead /></TableRow></TableHeader>
        <TableBody>
          {current.map((r, i) => (
            <TableRow key={i}>
              <TableCell>
                <NativeSelect aria-label="Capability" value={r.capability} onChange={(e) => setRows(current.map((x, n) => n === i ? { ...x, capability: e.target.value, provider: q.data.approved[e.target.value]?.[0] ?? "" } : x))}>
                  {caps.map((c) => <option key={c}>{c}</option>)}
                </NativeSelect>
              </TableCell>
              <TableCell><Input aria-label="Language or task" value={r.language_or_task ?? "*"} onChange={(e) => setRows(current.map((x, n) => n === i ? { ...x, language_or_task: e.target.value } : x))} className="max-w-40" /></TableCell>
              <TableCell>
                <NativeSelect aria-label="Provider" value={r.provider} onChange={(e) => setRows(current.map((x, n) => n === i ? { ...x, provider: e.target.value } : x))}>
                  {(q.data.approved[r.capability] ?? []).map((p) => <option key={p}>{p}</option>)}
                </NativeSelect>
              </TableCell>
              <TableCell><Button size="icon-xs" variant="ghost" aria-label="Remove" onClick={() => setRows(current.filter((_, n) => n !== i))}><Trash2 aria-hidden="true" /></Button></TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      {save.isError ? <Alert variant="destructive"><AlertDescription>{errorMessage(save.error)}</AlertDescription></Alert> : null}
      <div className="flex gap-2">
        <Button variant="outline" onClick={() => setRows([...current, { capability: "asr", language_or_task: "*", provider: q.data.approved.asr?.[0] ?? "" }])}>Add setting</Button>
        <Button onClick={() => save.mutate(current)} disabled={rows === null || save.isPending}>Save</Button>
      </div>
    </div>
  );
}
