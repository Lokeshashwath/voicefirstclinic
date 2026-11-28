"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, XCircle } from "lucide-react";
import { useState } from "react";

import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { NativeSelect } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import { api, errorMessage, type Schemas, unwrap } from "@/lib/api/client";

import { AUTH_LABEL, type Connection, CONNECTOR_LABEL, DOC_LABEL } from "./labels";

type ConnectorType = Schemas["ConnectionCreate"]["connector_type"];
type AuthType = NonNullable<Schemas["ConnectionCreate"]["auth_type"]>;
type SyncMode = "manual" | "auto_on_approval";
type DocType = "clinical_note" | "prescription" | "discharge_summary";
const DOC_TYPES: DocType[] = ["clinical_note", "prescription", "discharge_summary"];

const AUTH_FOR: Record<ConnectorType, AuthType[]> = {
  fhir_r4: ["none", "basic", "bearer", "oauth2_client_credentials", "smart_backend_services", "smart_app_launch"],
  rest: ["none", "basic", "bearer", "oauth2_client_credentials"],
  webhook: ["hmac"],
  hl7v2: ["none"],
};

const FIELDS: Record<string, { key: string; label: string; secret?: boolean; multiline?: boolean; optional?: boolean }[]> = {
  none: [],
  basic: [{ key: "username", label: "Username" }, { key: "password", label: "Password", secret: true }],
  bearer: [{ key: "token", label: "Token", secret: true }],
  oauth2_client_credentials: [
    { key: "token_url", label: "Token URL" },
    { key: "client_id", label: "Client ID" },
    { key: "client_secret", label: "Client secret", secret: true },
    { key: "scope", label: "Scope", optional: true },
  ],
  smart_backend_services: [
    { key: "client_id", label: "Client ID" },
    { key: "private_key_pem", label: "Private key (PEM)", secret: true, multiline: true },
    { key: "key_id", label: "Key ID (kid)", optional: true },
    { key: "scope", label: "Scope", optional: true },
    { key: "token_url", label: "Token URL (blank: discover from the server)", optional: true },
  ],
  smart_app_launch: [
    { key: "client_id", label: "Client ID" },
    { key: "redirect_uri", label: "Redirect URI (this app's /smart/callback address)" },
    { key: "client_secret", label: "Client secret (confidential clients only)", secret: true, optional: true },
    { key: "scope", label: "Scope", optional: true },
  ],
  hmac: [{ key: "secret", label: "Signing secret (at least 32 characters)", secret: true }],
};

const PLACEHOLDER: Record<ConnectorType, string> = {
  fhir_r4: "https://ehr.example-hospital.in/fhir",
  rest: "https://his.example-hospital.in/api",
  webhook: "https://his.example-hospital.in/hooks/copilot",
  hl7v2: "mllp://10.0.0.15:2575",
};

export function CredentialFields({ authType, values, onChange, replacing }: {
  authType: string; values: Record<string, string>; onChange: (v: Record<string, string>) => void; replacing?: boolean;
}) {
  const fields = FIELDS[authType] ?? [];
  if (fields.length === 0) return null;
  return (
    <fieldset className="grid gap-2 rounded-md border p-3">
      <legend className="px-1 text-xs text-muted-foreground">
        Credentials {replacing ? "(leave blank to keep the stored ones)" : ""}. Stored encrypted and never shown again.
      </legend>
      {fields.map((f) => (
        <div key={f.key} className="grid gap-1">
          <Label htmlFor={`cred-${f.key}`}>{f.label}{f.optional ? " (optional)" : ""}</Label>
          {f.multiline ? (
            <Textarea id={`cred-${f.key}`} rows={4} autoComplete="off" value={values[f.key] ?? ""}
              onChange={(e) => onChange({ ...values, [f.key]: e.target.value })} />
          ) : (
            <Input id={`cred-${f.key}`} type={f.secret ? "password" : "text"} autoComplete="off" value={values[f.key] ?? ""}
              onChange={(e) => onChange({ ...values, [f.key]: e.target.value })} />
          )}
        </div>
      ))}
    </fieldset>
  );
}

export function cleanCredentials(authType: string, values: Record<string, string>): Record<string, string> | null {
  const fields = FIELDS[authType] ?? [];
  if (fields.length === 0) return null;
  const out: Record<string, string> = {};
  for (const f of fields) {
    const v = (values[f.key] ?? "").trim();
    if (v) out[f.key] = f.multiline ? values[f.key] ?? "" : v;
  }
  return Object.keys(out).length ? out : null;
}

export function CapabilityMatrix({ caps }: { caps: Schemas["Capabilities"] }) {
  const rows = Object.entries(caps.resources ?? {});
  if (rows.length === 0) return <p className="text-xs text-muted-foreground">Not discovered yet. Run the connection test.</p>;
  return (
    <div className="grid gap-2" data-testid="capabilities">
      <div className="flex flex-wrap gap-1.5">
        <Badge variant={caps.inbound_patients ? "default" : "outline"}>{caps.inbound_patients ? "Can import patients" : "No patient import"}</Badge>
        <Badge variant={caps.outbound_documents ? "default" : "outline"}>{caps.outbound_documents ? "Can receive documents" : "Cannot receive documents"}</Badge>
        {caps.document_bundle ? <Badge variant="secondary">Composition documents</Badge> : null}
      </div>
      <ul className="grid gap-0.5 text-xs sm:grid-cols-2">
        {rows.map(([type, interactions]) => (
          <li key={type}>
            <span className="font-medium">{type}</span>: {interactions.join(", ")}
            {caps.conditional_create?.includes(type) ? " · conditional create" : ""}
          </li>
        ))}
      </ul>
    </div>
  );
}

export function TestResult({ result }: { result: Schemas["ConnectionTestResult"] }) {
  return (
    <Alert variant={result.ok ? "default" : "destructive"} data-testid="test-result">
      <AlertDescription className="flex items-start gap-2">
        {result.ok ? <CheckCircle2 className="size-4 text-primary" aria-hidden="true" /> : <XCircle className="size-4" aria-hidden="true" />}
        <span>
          {result.message}
          {result.version ? ` · version ${result.version}` : ""}{result.software ? ` · ${result.software}` : ""} · {result.latency_ms} ms
        </span>
      </AlertDescription>
    </Alert>
  );
}

export function SyncPolicyForm({ conn, onSaved }: { conn: Connection; onSaved?: (c: Connection) => void }) {
  const qc = useQueryClient();
  const [policy, setPolicy] = useState<Record<string, string>>(conn.sync_policy);
  const save = useMutation({
    mutationFn: () => unwrap(api.PATCH("/api/v1/integrations/connections/{connection_id}", {
      params: { path: { connection_id: conn.id } },
      body: { sync_policy: Object.fromEntries(DOC_TYPES.map((d) => [d, (policy[d] ?? "manual") as SyncMode])) },
    })),
    onSuccess: (c) => {
      void qc.invalidateQueries({ queryKey: ["integration-connections"] });
      void qc.invalidateQueries({ queryKey: ["integration-connection", conn.id] });
      onSaved?.(c);
    },
  });
  const can = conn.capabilities.outbound_documents;
  return (
    <form className="grid gap-2" onSubmit={(e) => { e.preventDefault(); save.mutate(); }} aria-label="Sync policy">
      {!can ? <p className="text-sm text-muted-foreground">This connection cannot receive documents, so nothing is sent to it.</p> : null}
      {DOC_TYPES.map((d) => (
        <div key={d} className="flex items-center justify-between gap-3">
          <Label htmlFor={`policy-${d}`}>{DOC_LABEL[d]}</Label>
          <NativeSelect id={`policy-${d}`} value={policy[d] ?? "manual"} disabled={!can}
            onChange={(e) => setPolicy({ ...policy, [d]: e.target.value })}>
            <option value="manual">Send manually</option>
            <option value="auto_on_approval">Send automatically when approved</option>
          </NativeSelect>
        </div>
      ))}
      <p className="text-xs text-muted-foreground">Only doctor-approved documents are ever sent. Drafts never leave the system.</p>
      <div className="flex items-center gap-2">
        <Button type="submit" size="sm" disabled={!can || save.isPending}>{save.isPending ? "Saving…" : "Save sync policy"}</Button>
        {save.isSuccess ? <span className="text-sm text-muted-foreground" role="status">Saved.</span> : null}
        {save.isError ? <span role="alert" className="text-sm text-destructive">{errorMessage(save.error)}</span> : null}
      </div>
    </form>
  );
}

/** Steps 1–3 of the setup wizard: type → endpoint → authentication. Creates a draft connection. */
export function NewConnectionForm({ onCreated }: { onCreated: (c: Connection) => void }) {
  const [type, setType] = useState<ConnectorType>("fhir_r4");
  const [auth, setAuth] = useState<AuthType>("none");
  const [creds, setCreds] = useState<Record<string, string>>({});
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const [format, setFormat] = useState("auto");
  const create = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/integrations/connections", {
      body: {
        name, connector_type: type, base_url: url, auth_type: auth,
        credentials: cleanCredentials(auth, creds), settings: type === "fhir_r4" ? { document_format: format } : {}, sync_policy: {},
      },
    })),
    onSuccess: onCreated,
  });
  const chooseType = (t: ConnectorType) => {
    setType(t);
    const first = AUTH_FOR[t][0] ?? "none";
    setAuth(first);
    setCreds({});
  };
  return (
    <form className="grid gap-3" onSubmit={(e) => { e.preventDefault(); create.mutate(); }} aria-label="New connection">
      <div className="grid gap-1">
        <Label htmlFor="conn-type">1. Type</Label>
        <NativeSelect id="conn-type" value={type} onChange={(e) => chooseType(e.target.value as ConnectorType)}>
          {(Object.keys(AUTH_FOR) as ConnectorType[]).map((t) => <option key={t} value={t}>{CONNECTOR_LABEL[t]}</option>)}
        </NativeSelect>
      </div>
      <div className="grid gap-1">
        <Label htmlFor="conn-name">Name</Label>
        <Input id="conn-name" value={name} onChange={(e) => setName(e.target.value)} placeholder="City Hospital EHR" required minLength={2} maxLength={120} />
      </div>
      <div className="grid gap-1">
        <Label htmlFor="conn-url">2. Address</Label>
        <Input id="conn-url" value={url} onChange={(e) => setUrl(e.target.value)} placeholder={PLACEHOLDER[type]} required />
        <p className="text-xs text-muted-foreground">Use https:// for real systems. http:// is for local test servers only.</p>
      </div>
      {type === "fhir_r4" ? (
        <div className="grid gap-1">
          <Label htmlFor="conn-format">Document format</Label>
          <NativeSelect id="conn-format" value={format} onChange={(e) => setFormat(e.target.value)}>
            <option value="auto">Automatic (Composition when supported, otherwise DocumentReference + PDF)</option>
            <option value="composition_bundle">Composition document Bundle</option>
            <option value="document_reference">DocumentReference with the PDF</option>
          </NativeSelect>
        </div>
      ) : null}
      <div className="grid gap-1">
        <Label htmlFor="conn-auth">3. Authentication</Label>
        <NativeSelect id="conn-auth" value={auth} onChange={(e) => { setAuth(e.target.value as AuthType); setCreds({}); }}>
          {AUTH_FOR[type].map((a) => <option key={a} value={a}>{AUTH_LABEL[a]}</option>)}
        </NativeSelect>
      </div>
      <CredentialFields authType={auth} values={creds} onChange={setCreds} />
      {type === "rest" ? <p className="text-xs text-muted-foreground">REST endpoints and field mappings are set on the next screen.</p> : null}
      {create.isError ? <Alert variant="destructive"><AlertDescription>{errorMessage(create.error)}</AlertDescription></Alert> : null}
      <div><Button type="submit" disabled={create.isPending}>{create.isPending ? "Saving…" : "Save and continue"}</Button></div>
    </form>
  );
}
