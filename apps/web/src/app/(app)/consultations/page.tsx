"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";

import { ErrorState, PageHeader } from "@/components/page-header";
import { Card, CardContent } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { ConsultationTable } from "@/features/consultations/consultation-table";
import { api, errorMessage, unwrap } from "@/lib/api/client";

export default function ConsultationsPage() {
  const q = useQuery({ queryKey: ["consultations"], queryFn: () => unwrap(api.GET("/api/v1/consultations")) });
  return (
    <div className="grid max-w-6xl gap-4">
      <PageHeader
        title="Consultations"
        description={<>Start a consultation from a <Link href="/patients" className="text-primary hover:underline">patient&apos;s profile</Link>.</>}
      />
      <Card>
        <CardContent>
          {q.isPending ? <Skeleton className="h-32" /> : q.isError ? (
            <ErrorState message={errorMessage(q.error)} onRetry={() => void q.refetch()} />
          ) : <ConsultationTable rows={q.data} />}
        </CardContent>
      </Card>
    </div>
  );
}
