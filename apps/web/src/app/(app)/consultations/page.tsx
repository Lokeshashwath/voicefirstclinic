"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";

import { ErrorState, PageHeader } from "@/components/page-header";
import { Card, CardContent } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { DepartmentFilter } from "@/features/admin/department-filter";
import { ConsultationTable } from "@/features/consultations/consultation-table";
import { api, errorMessage, unwrap } from "@/lib/api/client";

export default function ConsultationsPage() {
  const [department, setDepartment] = useState("");
  const q = useQuery({
    queryKey: ["consultations", { department }],
    queryFn: () =>
      unwrap(api.GET("/api/v1/consultations", { params: { query: { department_id: department || null } } })),
  });
  return (
    <div className="grid max-w-6xl gap-4">
      <PageHeader
        title="Consultations"
        description={<>Start a conversation from a <Link href="/patients" className="text-primary hover:underline">patient&apos;s profile</Link>.</>}
        actions={<DepartmentFilter value={department} onChange={setDepartment} />}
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
