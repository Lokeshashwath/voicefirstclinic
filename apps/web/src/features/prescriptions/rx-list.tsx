"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { Pill } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";

import { ErrorState } from "@/components/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { api, errorMessage, unwrap } from "@/lib/api/client";
import { useAuth } from "@/lib/auth/auth-provider";

import { itemTitle } from "./rx-editor";

export function NewPrescriptionButton({ patientId, consultationId, onCreated }: {
  patientId: string; consultationId?: string; onCreated?: (id: string) => void;
}) {
  const router = useRouter();
  const { can } = useAuth();
  const create = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/prescriptions", {
      body: { patient_id: patientId, consultation_id: consultationId ?? null },
    })),
    onSuccess: (rx) => (onCreated ? onCreated(rx.id) : router.push(`/prescriptions/${rx.id}`)),
  });
  if (!can("rx:draft")) return null;
  return (
    <>
      <Button variant="outline" onClick={() => create.mutate()} disabled={create.isPending}>
        <Pill aria-hidden="true" /> {create.isPending ? "Creating…" : "New prescription"}
      </Button>
      {create.isError ? <span role="alert" className="text-sm text-destructive">{errorMessage(create.error)}</span> : null}
    </>
  );
}

export function PrescriptionList({ patientId, consultationId, departmentId, showPatient = true }: {
  patientId?: string; consultationId?: string; departmentId?: string; showPatient?: boolean;
}) {
  const q = useQuery({
    queryKey: ["prescriptions", { patientId, consultationId, departmentId }],
    queryFn: () => unwrap(api.GET("/api/v1/prescriptions", {
      params: { query: { patient_id: patientId ?? null, consultation_id: consultationId ?? null, department_id: departmentId || null } },
    })),
  });
  if (q.isPending) return <Skeleton className="h-24" />;
  if (q.isError) return <ErrorState message={errorMessage(q.error)} onRetry={() => void q.refetch()} />;
  if (q.data.length === 0) return <p className="text-sm text-muted-foreground">No prescriptions yet.</p>;
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>Date</TableHead>
          {showPatient ? <TableHead>Patient</TableHead> : null}
          <TableHead>Medicines</TableHead>
          <TableHead>Status</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {q.data.map((rx) => {
          const items = rx.content.items ?? [];
          return (
            <TableRow key={rx.id}>
              <TableCell>
                <Link href={`/prescriptions/${rx.id}`} className="text-primary hover:underline">
                  {new Date(rx.approved_at ?? rx.created_at).toLocaleString("en-IN")}
                </Link>
              </TableCell>
              {showPatient ? <TableCell>{rx.patient_name} · {rx.patient_mrn}</TableCell> : null}
              <TableCell className="max-w-72 truncate">
                {items.length ? items.map(itemTitle).join("; ") : <span className="text-muted-foreground">None yet</span>}
              </TableCell>
              <TableCell>
                <Badge variant={rx.status === "approved" ? "default" : "secondary"}>
                  {rx.status === "approved" ? "signed" : rx.status}
                </Badge>
                {rx.status === "draft" && rx.summary.open_clarifications ? (
                  <span className="ml-1 text-xs text-warning">{rx.summary.open_clarifications} question(s)</span>
                ) : null}
              </TableCell>
            </TableRow>
          );
        })}
      </TableBody>
    </Table>
  );
}
