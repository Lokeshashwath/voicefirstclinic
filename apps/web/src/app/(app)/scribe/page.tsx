"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";

import { ErrorState, PageHeader } from "@/components/page-header";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { api, errorMessage, unwrap } from "@/lib/api/client";

export default function ScribeQueuePage() {
  const q = useQuery({ queryKey: ["scribe-queue"], queryFn: () => unwrap(api.GET("/api/v1/scribe/queue")) });
  return (
    <div className="grid max-w-5xl gap-4">
      <PageHeader title="Medical Scribe" description="Draft notes waiting for your review. Nothing is final until you approve it." />
      <Card>
        <CardContent>
          {q.isPending ? <Skeleton className="h-32" /> : q.isError ? (
            <ErrorState message={errorMessage(q.error)} onRetry={() => void q.refetch()} />
          ) : q.data.length === 0 ? (
            <p className="text-sm text-muted-foreground">No drafts waiting. Notes are drafted when you stop a consultation.</p>
          ) : (
            <Table>
              <TableHeader>
                <TableRow><TableHead>Drafted</TableHead><TableHead>Status</TableHead><TableHead>Version</TableHead><TableHead>Source</TableHead></TableRow>
              </TableHeader>
              <TableBody>
                {q.data.map((n) => (
                  <TableRow key={n.id}>
                    <TableCell>
                      <Link href={`/consultations/${n.consultation_id}`} className="text-primary hover:underline">
                        {new Date(n.created_at).toLocaleString("en-IN")}
                      </Link>
                    </TableCell>
                    <TableCell>
                      <Badge variant={n.generation_status === "failed" ? "destructive" : "secondary"}>
                        {n.generation_status === "succeeded" ? "ready for review" : n.generation_status}
                      </Badge>
                    </TableCell>
                    <TableCell>v{n.current_version}</TableCell>
                    <TableCell>{n.ai_meta?.is_mock ? "Development mock" : String(n.ai_meta?.model ?? "—")}</TableCell>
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
