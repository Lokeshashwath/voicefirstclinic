"use client";

import { useMutation } from "@tanstack/react-query";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect } from "react";

import { ErrorState, PageHeader } from "@/components/page-header";
import { Skeleton } from "@/components/ui/skeleton";
import { api, errorMessage, unwrap } from "@/lib/api/client";

/** SMART App Launch entry point: the EHR opens /smart/launch?iss=…&launch=… (standalone: iss only). */
function Launch() {
  const params = useSearchParams();
  const iss = params.get("iss") ?? "";
  const launch = params.get("launch");
  const authorize = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/integrations/smart/authorize", { body: { iss, launch } })),
    onSuccess: (out) => window.location.assign(out.authorize_url),
  });
  const { mutate } = authorize;
  useEffect(() => {
    if (iss) mutate();
  }, [iss, mutate]);
  if (!iss) return <ErrorState message="The EHR did not say which server it is (missing iss). Launch again from the EHR." />;
  if (authorize.isError) return <ErrorState message={errorMessage(authorize.error)} />;
  return <p className="text-sm text-muted-foreground" role="status">Connecting to the EHR…</p>;
}

export default function SmartLaunchPage() {
  return (
    <div className="grid max-w-xl gap-3">
      <PageHeader title="Opening from the EHR" />
      <Suspense fallback={<Skeleton className="h-10" />}><Launch /></Suspense>
    </div>
  );
}
