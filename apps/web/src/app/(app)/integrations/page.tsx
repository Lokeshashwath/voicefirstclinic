"use client";

import { useQuery } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense } from "react";

import { ErrorState, PageHeader } from "@/components/page-header";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { buttonVariants } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { JobsTable } from "@/features/integrations/jobs";
import { ConnectionStatus, CONNECTOR_LABEL, when } from "@/features/integrations/labels";
import { EhrPatientSearch, StagedQueue } from "@/features/integrations/staged";
import { api, errorMessage, unwrap } from "@/lib/api/client";

function Stat({ label, value, tone }: { label: string; value: number | string; tone?: "warn" }) {
  return (
    <Card size="sm">
      <CardContent>
        <div className="text-xs text-muted-foreground">{label}</div>
        <div className={tone === "warn" && value ? "text-2xl font-semibold text-destructive" : "text-2xl font-semibold"}>{value}</div>
      </CardContent>
    </Card>
  );
}

function IntegrationsHub() {
  const params = useSearchParams();
  const job = params.get("job");
  const summary = useQuery({
    queryKey: ["integration-summary"],
    queryFn: () => unwrap(api.GET("/api/v1/integrations/summary")),
    refetchInterval: 10000,
  });
  const conns = useQuery({
    queryKey: ["integration-connections"],
    queryFn: () => unwrap(api.GET("/api/v1/integrations/connections")),
    refetchInterval: 10000,
  });
  const s = summary.data;
  return (
    <div className="grid max-w-6xl gap-4">
      <PageHeader
        title="EHR Integrations"
        description="Connections to hospital systems. Only doctor-approved documents are sent, and nothing received is added to a record without review."
        actions={<Link href="/integrations/new" className={buttonVariants()}><Plus aria-hidden="true" /> New connection</Link>}
      />
      {s && !s.integrated ? (
        <Alert><AlertDescription>This organization is in standalone mode. Switch to integrated or hybrid in Settings to use integrations.</AlertDescription></Alert>
      ) : null}
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-5" data-testid="integration-summary">
        <Stat label="Active connections" value={s ? `${s.active}/${s.connections}` : "…"} />
        <Stat label="Queued" value={s?.queued ?? "…"} />
        <Stat label="Failed" value={s?.failed ?? 0} tone="warn" />
        <Stat label="Action needed" value={s?.action_needed ?? 0} tone="warn" />
        <Stat label="Patients to review" value={s?.staged_patients ?? "…"} />
      </div>
      <Tabs defaultValue={job ? "jobs" : "connections"}>
        <TabsList>
          <TabsTrigger value="connections">Connections</TabsTrigger>
          <TabsTrigger value="jobs">Sync jobs</TabsTrigger>
          <TabsTrigger value="import">Import from EHR</TabsTrigger>
          <TabsTrigger value="review">Review queue</TabsTrigger>
        </TabsList>
        <TabsContent value="connections">
          <Card><CardContent>
            {conns.isPending ? <Skeleton className="h-24" /> : conns.isError ? <ErrorState message={errorMessage(conns.error)} onRetry={() => void conns.refetch()} /> : conns.data.length === 0 ? (
              <p className="text-sm text-muted-foreground">No connections yet. <Link className="text-primary hover:underline" href="/integrations/new">Add the first one</Link>.</p>
            ) : (
              <Table data-testid="connections-table">
                <TableHeader><TableRow><TableHead>Name</TableHead><TableHead>Type</TableHead><TableHead>Status</TableHead><TableHead>Last test</TableHead><TableHead>Queued</TableHead><TableHead>Failed</TableHead><TableHead>Synced 24 h / 7 d</TableHead></TableRow></TableHeader>
                <TableBody>
                  {conns.data.map((c) => (
                    <TableRow key={c.id}>
                      <TableCell><Link className="text-primary hover:underline" href={`/integrations/${c.id}`}>{c.name}</Link></TableCell>
                      <TableCell>{CONNECTOR_LABEL[c.connector_type] ?? c.connector_type}</TableCell>
                      <TableCell><ConnectionStatus status={c.status} />{c.status_reason ? <div className="text-xs text-muted-foreground">{c.status_reason}</div> : null}</TableCell>
                      <TableCell>{c.last_test_result ? `${c.last_test_result.ok ? "Passed" : "Failed"} · ${when(c.last_tested_at)}` : "Never"}</TableCell>
                      <TableCell>{c.counts.queued}</TableCell>
                      <TableCell className={c.counts.failed ? "text-destructive" : undefined}>{c.counts.failed}</TableCell>
                      <TableCell>{c.counts.succeeded_24h} / {c.counts.succeeded_7d}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
          </CardContent></Card>
        </TabsContent>
        <TabsContent value="jobs"><Card><CardContent><JobsTable initialJob={job} /></CardContent></Card></TabsContent>
        <TabsContent value="import"><Card><CardContent>{conns.data ? (
          <EhrPatientSearch sources={conns.data.filter((c) => c.status === "active" && c.capabilities.inbound_patients)} />
        ) : <Skeleton className="h-16" />}</CardContent></Card></TabsContent>
        <TabsContent value="review"><Card><CardContent><StagedQueue /></CardContent></Card></TabsContent>
      </Tabs>
    </div>
  );
}

export default function IntegrationsPage() {
  return <Suspense fallback={<Skeleton className="h-48" />}><IntegrationsHub /></Suspense>;
}
