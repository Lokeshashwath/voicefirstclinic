"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, PauseCircle, PlayCircle, PlugZap } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";

import { ErrorState, PageHeader } from "@/components/page-header";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import {
  CapabilityMatrix,
  cleanCredentials,
  CredentialFields,
  SyncPolicyForm,
  TestResult,
} from "@/features/integrations/connection-form";
import { JobsTable } from "@/features/integrations/jobs";
import { AUTH_LABEL, type Connection, ConnectionStatus, CONNECTOR_LABEL, when } from "@/features/integrations/labels";
import { EndpointSettings, MappingEditor } from "@/features/integrations/mapping-editor";
import { api, errorMessage, unwrap } from "@/lib/api/client";

function EditConnection({ conn }: { conn: Connection }) {
  const qc = useQueryClient();
  const [name, setName] = useState(conn.name);
  const [url, setUrl] = useState(conn.base_url);
  const [creds, setCreds] = useState<Record<string, string>>({});
  const save = useMutation({
    mutationFn: () => unwrap(api.PATCH("/api/v1/integrations/connections/{connection_id}", {
      params: { path: { connection_id: conn.id } },
      body: { name, base_url: url, credentials: cleanCredentials(conn.auth_type, creds) },
    })),
    onSuccess: () => { setCreds({}); void qc.invalidateQueries({ queryKey: ["integration-connection", conn.id] }); },
  });
  return (
    <form className="grid gap-2" onSubmit={(e) => { e.preventDefault(); save.mutate(); }} aria-label="Connection settings">
      <div className="grid gap-1"><Label htmlFor="edit-name">Name</Label><Input id="edit-name" value={name} onChange={(e) => setName(e.target.value)} /></div>
      <div className="grid gap-1"><Label htmlFor="edit-url">Address</Label><Input id="edit-url" value={url} onChange={(e) => setUrl(e.target.value)} /></div>
      <p className="text-xs text-muted-foreground">Authentication: {AUTH_LABEL[conn.auth_type] ?? conn.auth_type}{conn.has_credentials ? " · credentials stored" : ""}</p>
      <CredentialFields authType={conn.auth_type} values={creds} onChange={setCreds} replacing={conn.has_credentials} />
      {save.isError ? <Alert variant="destructive"><AlertDescription>{errorMessage(save.error)}</AlertDescription></Alert> : null}
      <div className="flex items-center gap-2">
        <Button type="submit" size="sm" variant="outline" disabled={save.isPending}>Save settings</Button>
        {save.isSuccess ? <span role="status" className="text-sm text-muted-foreground">Saved. Test the connection to use the new settings.</span> : null}
      </div>
    </form>
  );
}

export default function ConnectionPage() {
  const { id } = useParams<{ id: string }>();
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: ["integration-connection", id],
    queryFn: () => unwrap(api.GET("/api/v1/integrations/connections/{connection_id}", { params: { path: { connection_id: id } } })),
  });
  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ["integration-connection", id] });
    void qc.invalidateQueries({ queryKey: ["integration-connections"] });
    void qc.invalidateQueries({ queryKey: ["integration-summary"] });
  };
  const test = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/integrations/connections/{connection_id}/test", { params: { path: { connection_id: id } } })),
    onSuccess: refresh,
  });
  const pause = useMutation({
    mutationFn: (paused: boolean) => unwrap(api.POST(
      paused ? "/api/v1/integrations/connections/{connection_id}/pause" : "/api/v1/integrations/connections/{connection_id}/resume",
      { params: { path: { connection_id: id } } },
    )),
    onSuccess: refresh,
  });
  if (q.isPending) return <Skeleton className="h-64 max-w-4xl" />;
  if (q.isError) return <ErrorState message={errorMessage(q.error)} onRetry={() => void q.refetch()} />;
  const c = q.data;
  const result = test.data?.result ?? c.last_test_result;
  return (
    <div className="grid max-w-5xl gap-4">
      <Link href="/integrations" className="inline-flex w-fit items-center gap-1 text-sm text-primary hover:underline">
        <ArrowLeft className="size-4" aria-hidden="true" /> EHR Integrations
      </Link>
      <PageHeader
        title={c.name}
        description={<>{CONNECTOR_LABEL[c.connector_type] ?? c.connector_type} · <span className="font-mono">{c.base_url}</span></>}
        actions={
          <>
            <ConnectionStatus status={c.status} />
            <Button onClick={() => test.mutate()} disabled={test.isPending}><PlugZap aria-hidden="true" /> {test.isPending ? "Testing…" : "Test connection"}</Button>
            {c.status === "active" ? <Button variant="outline" onClick={() => pause.mutate(true)}><PauseCircle aria-hidden="true" /> Pause</Button> : null}
            {c.status === "paused" ? <Button variant="outline" onClick={() => pause.mutate(false)}><PlayCircle aria-hidden="true" /> Resume</Button> : null}
          </>
        }
      />
      {c.status_reason ? <Alert variant={c.status === "error" ? "destructive" : "default"}><AlertDescription>{c.status_reason}</AlertDescription></Alert> : null}
      {test.isError ? <Alert variant="destructive"><AlertDescription>{errorMessage(test.error)}</AlertDescription></Alert> : null}
      {result ? <TestResult result={result} /> : <p className="text-sm text-muted-foreground">Not tested yet. Test the connection to discover what it supports.</p>}
      {c.last_tested_at ? <p className="-mt-2 text-xs text-muted-foreground">Last tested {when(c.last_tested_at)}</p> : null}
      <div className="grid gap-4 md:grid-cols-2">
        <Card size="sm">
          <CardHeader><CardTitle className="text-sm">What it supports</CardTitle></CardHeader>
          <CardContent><CapabilityMatrix caps={c.capabilities} /></CardContent>
        </Card>
        <Card size="sm">
          <CardHeader><CardTitle className="text-sm">What to send</CardTitle></CardHeader>
          <CardContent><SyncPolicyForm key={c.updated_at} conn={c} /></CardContent>
        </Card>
      </div>
      {c.inbound_url ? (
        <Card size="sm">
          <CardHeader><CardTitle className="text-sm">Receiving events</CardTitle></CardHeader>
          <CardContent className="grid gap-1 text-sm">
            <p>The hospital posts signed events to <span className="font-mono" data-testid="inbound-url">{c.inbound_url}</span>.</p>
            <p className="text-xs text-muted-foreground">Headers: X-Timestamp and X-Signature (sha256 HMAC of &quot;timestamp.body&quot;). Requests older than 5 minutes are refused. Received records wait in the review queue.</p>
          </CardContent>
        </Card>
      ) : null}
      {c.connector_type === "rest" ? (
        <Card size="sm">
          <CardHeader><CardTitle className="text-sm">REST endpoints</CardTitle></CardHeader>
          <CardContent><EndpointSettings key={c.updated_at} conn={c} /></CardContent>
        </Card>
      ) : null}
      {c.connector_type === "rest" || c.connector_type === "webhook" ? (
        <Card size="sm">
          <CardHeader><CardTitle className="text-sm">Field mappings</CardTitle></CardHeader>
          <CardContent><MappingEditor conn={c} /></CardContent>
        </Card>
      ) : null}
      <Card size="sm">
        <CardHeader><CardTitle className="text-sm">Settings</CardTitle></CardHeader>
        <CardContent><EditConnection key={c.updated_at} conn={c} /></CardContent>
      </Card>
      <Card size="sm">
        <CardHeader><CardTitle className="text-sm">Sync jobs for this connection</CardTitle></CardHeader>
        <CardContent><JobsTable connectionId={c.id} /></CardContent>
      </Card>
    </div>
  );
}
