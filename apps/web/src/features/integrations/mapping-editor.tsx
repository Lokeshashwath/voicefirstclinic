"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Trash2 } from "lucide-react";
import { useState } from "react";

import { ErrorState } from "@/components/page-header";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { NativeSelect } from "@/components/ui/native-select";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import { api, errorMessage, type Schemas, unwrap } from "@/lib/api/client";

import type { Connection } from "./labels";

type Mapping = Schemas["MappingIn"];
const TRANSFORMS = ["", "date_format", "code_map", "lookup_table", "concat", "split_name", "unit_convert", "default"];
const RESOURCE_TYPES = ["patient", "allergy", "condition", "medication", "document"];

function parseJson(text: string): { ok: true; value: Record<string, unknown> } | { ok: false; error: string } {
  try {
    const v: unknown = JSON.parse(text || "{}");
    if (typeof v !== "object" || v === null || Array.isArray(v)) return { ok: false, error: "Expected a JSON object" };
    return { ok: true, value: v as Record<string, unknown> };
  } catch {
    return { ok: false, error: "Not valid JSON" };
  }
}

export function EndpointSettings({ conn }: { conn: Connection }) {
  const qc = useQueryClient();
  const [text, setText] = useState(() => JSON.stringify(conn.settings.endpoints ?? {}, null, 2));
  const parsed = parseJson(text);
  const save = useMutation({
    mutationFn: () => {
      if (!parsed.ok) throw new Error(parsed.error);
      return unwrap(api.PATCH("/api/v1/integrations/connections/{connection_id}", {
        params: { path: { connection_id: conn.id } }, body: { settings: { ...conn.settings, endpoints: parsed.value } },
      }));
    },
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["integration-connection", conn.id] }),
  });
  return (
    <form className="grid gap-2" onSubmit={(e) => { e.preventDefault(); save.mutate(); }} aria-label="REST endpoints">
      <Label htmlFor="endpoints">Endpoints (JSON)</Label>
      <Textarea id="endpoints" rows={10} className="font-mono text-xs" value={text} onChange={(e) => setText(e.target.value)} />
      <p className="text-xs text-muted-foreground">
        Names: test, search_patients, get_patient, list_allergies, list_conditions, list_medications, push_document. Paths are
        relative to the address. Placeholders: {"{external_id}"}, {"{identifier_value}"}, {"{family_name}"}, {"{given_name}"}, {"{birth_date}"}.
      </p>
      {!parsed.ok ? <p role="alert" className="text-sm text-destructive">{parsed.error}</p> : null}
      {save.isError ? <Alert variant="destructive"><AlertDescription>{errorMessage(save.error)}</AlertDescription></Alert> : null}
      <div className="flex items-center gap-2">
        <Button type="submit" size="sm" disabled={!parsed.ok || save.isPending}>Save endpoints</Button>
        {save.isSuccess ? <span role="status" className="text-sm text-muted-foreground">Saved. Test the connection again to use it.</span> : null}
      </div>
    </form>
  );
}

export function MappingEditor({ conn }: { conn: Connection }) {
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: ["integration-mappings", conn.id],
    queryFn: () => unwrap(api.GET("/api/v1/integrations/connections/{connection_id}/mappings", { params: { path: { connection_id: conn.id } } })),
  });
  const [rows, setRows] = useState<Mapping[] | null>(null);
  const [params, setParams] = useState<Record<number, string>>({});
  const current: Mapping[] = rows ?? (q.data ?? []).map((m) => ({
    resource_type: m.resource_type, direction: m.direction, canonical_path: m.canonical_path, external_path: m.external_path,
    transform: m.transform ?? null, transform_params: m.transform_params ?? {}, required: m.required ?? false,
  }));
  const setRow = (i: number, patch: Partial<Mapping>) => setRows(current.map((r, n) => (n === i ? { ...r, ...patch } : r)));
  const save = useMutation({
    mutationFn: () => unwrap(api.PUT("/api/v1/integrations/connections/{connection_id}/mappings", {
      params: { path: { connection_id: conn.id } }, body: { mappings: current },
    })),
    onSuccess: () => {
      setRows(null);
      void qc.invalidateQueries({ queryKey: ["integration-mappings", conn.id] });
      void qc.invalidateQueries({ queryKey: ["integration-connection", conn.id] });
    },
  });
  const [dryType, setDryType] = useState("patient");
  const [dryDir, setDryDir] = useState<"inbound" | "outbound">("inbound");
  const [sample, setSample] = useState("{}");
  const dry = useMutation({
    mutationFn: () => {
      const s = parseJson(sample);
      if (!s.ok) throw new Error(s.error);
      return unwrap(api.POST("/api/v1/integrations/connections/{connection_id}/mappings/dry-run", {
        params: { path: { connection_id: conn.id } },
        body: { resource_type: dryType, direction: dryDir, sample: s.value, mappings: current },
      }));
    },
  });
  if (q.isPending) return <Skeleton className="h-24" />;
  if (q.isError) return <ErrorState message={errorMessage(q.error)} onRetry={() => void q.refetch()} />;
  return (
    <div className="grid gap-4">
      <div className="overflow-x-auto">
        <table className="w-full text-sm" aria-label="Field mappings">
          <thead className="text-left text-xs text-muted-foreground">
            <tr><th className="p-1">Resource</th><th className="p-1">Direction</th><th className="p-1">Canonical field</th><th className="p-1">External field</th><th className="p-1">Transform</th><th className="p-1">Parameters (JSON)</th><th className="p-1">Required</th><th /></tr>
          </thead>
          <tbody>
            {current.map((m, i) => (
              <tr key={i} className="align-top">
                <td className="p-1"><NativeSelect aria-label={`Row ${i + 1} resource`} value={m.resource_type} onChange={(e) => setRow(i, { resource_type: e.target.value })}>{RESOURCE_TYPES.map((r) => <option key={r}>{r}</option>)}</NativeSelect></td>
                <td className="p-1"><NativeSelect aria-label={`Row ${i + 1} direction`} value={m.direction} onChange={(e) => setRow(i, { direction: e.target.value as Mapping["direction"] })}><option>inbound</option><option>outbound</option></NativeSelect></td>
                <td className="p-1"><Input aria-label={`Row ${i + 1} canonical field`} value={m.canonical_path} onChange={(e) => setRow(i, { canonical_path: e.target.value })} /></td>
                <td className="p-1"><Input aria-label={`Row ${i + 1} external field`} value={m.external_path} onChange={(e) => setRow(i, { external_path: e.target.value })} /></td>
                <td className="p-1"><NativeSelect aria-label={`Row ${i + 1} transform`} value={m.transform ?? ""} onChange={(e) => setRow(i, { transform: e.target.value || null })}>{TRANSFORMS.map((t) => <option key={t} value={t}>{t || "none"}</option>)}</NativeSelect></td>
                <td className="p-1">
                  <Input aria-label={`Row ${i + 1} parameters`} className="font-mono text-xs"
                    value={params[i] ?? JSON.stringify(m.transform_params ?? {})}
                    onChange={(e) => {
                      setParams({ ...params, [i]: e.target.value });
                      const p = parseJson(e.target.value);
                      if (p.ok) setRow(i, { transform_params: p.value });
                    }} />
                </td>
                <td className="p-1 text-center"><input type="checkbox" aria-label={`Row ${i + 1} required`} checked={!!m.required} onChange={(e) => setRow(i, { required: e.target.checked })} /></td>
                <td className="p-1"><Button type="button" size="icon-xs" variant="ghost" aria-label={`Remove row ${i + 1}`} onClick={() => setRows(current.filter((_, n) => n !== i))}><Trash2 aria-hidden="true" /></Button></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <Button type="button" size="sm" variant="outline" onClick={() => setRows([...current, { resource_type: "patient", direction: "inbound", canonical_path: "", external_path: "", transform: null, transform_params: {}, required: false }])}>
          <Plus aria-hidden="true" /> Add field
        </Button>
        <Button type="button" size="sm" onClick={() => save.mutate()} disabled={save.isPending || rows === null}>Save mappings (new version)</Button>
        {save.isError ? <span role="alert" className="text-sm text-destructive">{errorMessage(save.error)}</span> : null}
      </div>
      <p className="text-xs text-muted-foreground">Transforms come from a fixed list. Nothing in a mapping is run as code.</p>

      <fieldset className="grid gap-2 rounded-md border p-3">
        <legend className="px-1 text-sm font-medium">Dry run</legend>
        <div className="flex flex-wrap gap-2">
          <NativeSelect aria-label="Dry run resource" value={dryType} onChange={(e) => setDryType(e.target.value)}>{RESOURCE_TYPES.map((r) => <option key={r}>{r}</option>)}</NativeSelect>
          <NativeSelect aria-label="Dry run direction" value={dryDir} onChange={(e) => setDryDir(e.target.value as "inbound" | "outbound")}><option>inbound</option><option>outbound</option></NativeSelect>
        </div>
        <Label htmlFor="dry-sample">Sample payload (JSON, synthetic data only)</Label>
        <Textarea id="dry-sample" rows={5} className="font-mono text-xs" value={sample} onChange={(e) => setSample(e.target.value)} />
        <div><Button type="button" size="sm" variant="outline" onClick={() => dry.mutate()} disabled={dry.isPending}>Run dry run</Button></div>
        {dry.isError ? <p role="alert" className="text-sm text-destructive">{errorMessage(dry.error)}</p> : null}
        {dry.data ? (
          <div className="grid gap-1" data-testid="dry-run-result">
            <p className={dry.data.ok ? "text-sm text-primary" : "text-sm text-destructive"}>{dry.data.ok ? "The sample maps cleanly." : "The sample does not map:"}</p>
            {dry.data.errors.length ? <ul className="list-disc pl-5 text-sm">{dry.data.errors.map((e) => <li key={e}>{e}</li>)}</ul> : null}
            <pre className="overflow-x-auto rounded bg-muted p-2 text-xs">{JSON.stringify(dry.data.output, null, 2)}</pre>
          </div>
        ) : null}
      </fieldset>
    </div>
  );
}
