"use client";

import { useQuery } from "@tanstack/react-query";
import { UserPlus } from "lucide-react";
import Link from "next/link";

import { ErrorState, PageHeader } from "@/components/page-header";
import { buttonVariants } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { api, errorMessage, unwrap, type Schemas } from "@/lib/api/client";
import { useAuth } from "@/lib/auth/auth-provider";

function WidgetCard({ w }: { w: Schemas["Widget"] }) {
  return (
    <Card size="sm" aria-disabled={!w.available} className={w.available ? undefined : "opacity-70"}>
      <CardHeader>
        <CardDescription>{w.label}</CardDescription>
        <CardTitle className="text-3xl tabular-nums">
          {w.available ? w.value?.toLocaleString("en-IN") : <span className="text-base text-muted-foreground">—</span>}
        </CardTitle>
      </CardHeader>
      {!w.available ? (
        <CardContent className="text-xs text-muted-foreground">Available from phase {w.available_from_phase}</CardContent>
      ) : null}
    </Card>
  );
}

export default function DashboardPage() {
  const { user, can } = useAuth();
  const platformStaff = !!user && !user.organization;
  const summary = useQuery({
    queryKey: ["dashboard"],
    queryFn: () => unwrap(api.GET("/api/v1/dashboard/summary")),
    enabled: !platformStaff,
  });
  if (platformStaff) {
    return (
      <PageHeader
        title={`Welcome, ${user.full_name}`}
        description={<>Platform staff work in the <Link href="/platform" className="text-primary hover:underline">platform console</Link>.</>}
      />
    );
  }

  return (
    <>
      <PageHeader
        title={`Welcome, ${user?.full_name ?? ""}`}
        description="Today at a glance."
        actions={
          can("patient:write") ? (
            <Link href="/patients/new" className={buttonVariants()}>
              <UserPlus aria-hidden="true" /> New patient
            </Link>
          ) : null
        }
      />
      {summary.isError ? (
        <ErrorState message={errorMessage(summary.error)} onRetry={() => void summary.refetch()} />
      ) : (
        <section aria-label="Summary" className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
          {summary.isPending
            ? Array.from({ length: 8 }, (_, i) => <Skeleton key={i} className="h-24" />)
            : summary.data.widgets.map((w) => <WidgetCard key={w.key} w={w} />)}
        </section>
      )}
    </>
  );
}
