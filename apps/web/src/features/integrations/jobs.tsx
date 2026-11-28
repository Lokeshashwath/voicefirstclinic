"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";

import { ErrorState } from "@/components/page-header";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import { NativeSelect } from "@/components/ui/native-select";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { api, errorMessage, unwrap } from "@/lib/api/client";
import { useAuth } from "@/lib/auth/auth-provider";

import { DOC_SINGULAR, type Job, JobStatus, when } from "./labels";

const FILTERS = [
  { value: "", label: "All" },
  { value: "queued", label: "Queued or retrying" },
  { value: "failed", label: "Failed" },
  { value: "failed_permanent", label: "Action needed" },
  { value: "succeeded", label: "Synced" },
  { value: "cancelled", label: "Cancelled" },
];

function docHref(job: Job): string | null {
  if (job.local_resource_type === "prescription") return `/prescriptions/${job.local_resource_id}`;
  if (job.local_resource_type === "discharge_summary") return `/discharge/${job.local_resource_id}`;
  return null; // notes open from their consultation
}

function useJobActions() {
  const qc = useQueryClient();
  const done = () => {
    void qc.invalidateQueries({ queryKey: ["integration-jobs"] });
    void qc.invalidateQueries({ queryKey: ["integration-job"] });
    void qc.invalidateQueries({ queryKey: ["integration-summary"] });
  };
  const retry = useMutation({
    mutationFn: (id: string) => unwrap(api.POST("/api/v1/integrations/jobs/{job_id}/retry", { params: { path: { job_id: id } } })),
    onSuccess: done,
  });
  const cancel = useMutation({
    mutationFn: (id: string) => unwrap(api.POST("/api/v1/integrations/jobs/{job_id}/cancel", { params: { path: { job_id: id } } })),
    onSuccess: done,
  });
  return { retry, cancel };
}

export function JobDialog({ jobId, onClose }: { jobId: string | null; onClose: () => void }) {
  const { can } = useAuth();
  const { retry, cancel } = useJobActions();
  const q = useQuery({
    queryKey: ["integration-job", jobId],
    queryFn: () => unwrap(api.GET("/api/v1/integrations/jobs/{job_id}", { params: { path: { job_id: jobId ?? "" } } })),
    enabled: !!jobId,
    refetchInterval: (query) =>
      ["pending", "in_progress", "failed_retryable"].includes(query.state.data?.status ?? "") ? 2000 : false,
  });
  const j = q.data;
  return (
    <Dialog open={!!jobId} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>Sync job</DialogTitle>
          <DialogDescription>Every attempt is logged with ids, codes and timings only. No patient data is kept in logs.</DialogDescription>
        </DialogHeader>
        {!j ? <Skeleton className="h-32" /> : (
          <div className="grid gap-3 text-sm" data-testid="job-detail">
            <dl className="grid grid-cols-[10rem_1fr] gap-x-3 gap-y-1">
              <dt className="text-muted-foreground">Document</dt>
              <dd>
                {docHref(j) ? (
                  <Link className="text-primary hover:underline" href={docHref(j) ?? ""}>{DOC_SINGULAR[j.local_resource_type]} · version {j.local_version}</Link>
                ) : <>{DOC_SINGULAR[j.local_resource_type]} · version {j.local_version}</>}
              </dd>
              <dt className="text-muted-foreground">Connection</dt><dd>{j.connection_name}</dd>
              <dt className="text-muted-foreground">Status</dt><dd><JobStatus status={j.status} /></dd>
              <dt className="text-muted-foreground">Attempts</dt><dd>{j.attempt_count} of {j.max_attempts}</dd>
              {j.next_attempt_at ? <><dt className="text-muted-foreground">Next attempt</dt><dd>{when(j.next_attempt_at)}</dd></> : null}
              {j.external_id ? <><dt className="text-muted-foreground">In the EHR</dt><dd className="font-mono text-xs">{j.external_id}</dd></> : null}
              {j.last_error_message ? <><dt className="text-muted-foreground">Last error</dt><dd>{j.last_error_message}</dd></> : null}
            </dl>
            {j.action_hint ? <p className="rounded-md border bg-muted/40 p-2">{j.action_hint}</p> : null}
            <Table>
              <TableHeader><TableRow><TableHead>Attempt</TableHead><TableHead>Outcome</TableHead><TableHead>HTTP</TableHead><TableHead>Code</TableHead><TableHead>Time</TableHead><TableHead>When</TableHead></TableRow></TableHeader>
              <TableBody>
                {j.logs.map((l, i) => (
                  <TableRow key={i}>
                    <TableCell>{l.attempt}</TableCell><TableCell>{l.outcome.replace("_", " ")}</TableCell>
                    <TableCell>{l.response_status ?? "—"}</TableCell><TableCell>{l.error_code ?? "—"}</TableCell>
                    <TableCell>{l.duration_ms} ms</TableCell><TableCell>{when(l.created_at)}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
            {can("sync:approve") ? (
              <div className="flex gap-2">
                {["failed_permanent", "failed_retryable", "cancelled"].includes(j.status) ? (
                  <Button size="sm" onClick={() => retry.mutate(j.id)} disabled={retry.isPending}>Retry now</Button>
                ) : null}
                {["pending", "failed_retryable", "failed_permanent"].includes(j.status) ? (
                  <Button size="sm" variant="outline" onClick={() => cancel.mutate(j.id)} disabled={cancel.isPending}>Cancel</Button>
                ) : null}
                {retry.isError || cancel.isError ? <span role="alert" className="text-destructive">{errorMessage(retry.error ?? cancel.error)}</span> : null}
              </div>
            ) : null}
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}

export function JobsTable({ connectionId, initialJob }: { connectionId?: string; initialJob?: string | null }) {
  const [status, setStatus] = useState("");
  const [open, setOpen] = useState<string | null>(initialJob ?? null);
  const q = useQuery({
    queryKey: ["integration-jobs", { connectionId, status }],
    queryFn: () => unwrap(api.GET("/api/v1/integrations/jobs", {
      params: { query: { connection_id: connectionId ?? null, status: status || null, limit: 200 } },
    })),
    refetchInterval: 5000,
  });
  return (
    <div className="grid gap-3">
      <div className="flex items-end gap-2">
        <div className="grid gap-1">
          <Label htmlFor="job-filter">Show</Label>
          <NativeSelect id="job-filter" value={status} onChange={(e) => setStatus(e.target.value)}>
            {FILTERS.map((f) => <option key={f.value} value={f.value}>{f.label}</option>)}
          </NativeSelect>
        </div>
      </div>
      {q.isPending ? <Skeleton className="h-24" /> : q.isError ? <ErrorState message={errorMessage(q.error)} onRetry={() => void q.refetch()} /> : q.data.length === 0 ? (
        <p className="text-sm text-muted-foreground">No sync jobs yet. Approved documents appear here when a connection syncs them.</p>
      ) : (
        <Table data-testid="jobs-table">
          <TableHeader>
            <TableRow><TableHead>Queued</TableHead><TableHead>Document</TableHead><TableHead>Connection</TableHead><TableHead>Status</TableHead><TableHead>Attempts</TableHead><TableHead /></TableRow>
          </TableHeader>
          <TableBody>
            {q.data.map((j) => (
              <TableRow key={j.id} data-testid="job-row">
                <TableCell>{when(j.created_at)}</TableCell>
                <TableCell>{DOC_SINGULAR[j.local_resource_type]} v{j.local_version}</TableCell>
                <TableCell>{j.connection_name}</TableCell>
                <TableCell><JobStatus status={j.status} />{j.status === "failed_retryable" && j.next_attempt_at ? <span className="ml-1 text-xs text-muted-foreground">next {when(j.next_attempt_at)}</span> : null}</TableCell>
                <TableCell>{j.attempt_count}/{j.max_attempts}</TableCell>
                <TableCell><Button size="xs" variant="outline" onClick={() => setOpen(j.id)}>Details</Button></TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
      <JobDialog jobId={open} onClose={() => setOpen(null)} />
    </div>
  );
}
