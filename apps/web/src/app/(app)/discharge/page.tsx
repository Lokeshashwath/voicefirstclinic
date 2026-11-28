"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";

import { ErrorState, PageHeader } from "@/components/page-header";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { api, errorMessage, unwrap } from "@/lib/api/client";

export default function DischargeListPage() {
  const q = useQuery({ queryKey: ["discharges", "all"], queryFn: () => unwrap(api.GET("/api/v1/discharge")) });
  return (
    <div className="grid max-w-5xl gap-4">
      <PageHeader title="Discharge Summaries"
        description={<>Start one from the Admissions tab of a <Link href="/patients" className="text-primary hover:underline">patient&apos;s profile</Link>.</>} />
      <Card>
        <CardContent>
          {q.isPending ? <Skeleton className="h-24" /> : q.isError ? (
            <ErrorState message={errorMessage(q.error)} onRetry={() => void q.refetch()} />
          ) : q.data.length === 0 ? <p className="text-sm text-muted-foreground">No discharge summaries yet.</p> : (
            <Table>
              <TableHeader><TableRow><TableHead>Created</TableHead><TableHead>Patient</TableHead><TableHead>Status</TableHead></TableRow></TableHeader>
              <TableBody>
                {q.data.map((d) => (
                  <TableRow key={d.id}>
                    <TableCell><Link href={`/discharge/${d.id}`} className="text-primary hover:underline">{new Date(d.created_at).toLocaleString("en-IN")}</Link></TableCell>
                    <TableCell>{d.patient_name} · {d.patient_mrn}</TableCell>
                    <TableCell><Badge variant={d.status === "approved" ? "default" : "secondary"}>{d.status}</Badge></TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
