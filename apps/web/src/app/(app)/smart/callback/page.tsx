"use client";

import { useMutation } from "@tanstack/react-query";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useRef } from "react";

import { ErrorState, PageHeader } from "@/components/page-header";
import { Skeleton } from "@/components/ui/skeleton";
import { api, errorMessage, unwrap } from "@/lib/api/client";

/** The EHR returns here. A linked patient opens a new consultation; an unlinked one goes to review first. */
function Callback() {
  const params = useSearchParams();
  const router = useRouter();
  const code = params.get("code") ?? "";
  const state = params.get("state") ?? "";
  const error = params.get("error");
  const started = useRef(false);
  const finish = useMutation({
    mutationFn: async () => {
      const ctx = await unwrap(api.POST("/api/v1/integrations/smart/callback", { body: { code, state } }));
      if (ctx.patient_id) {
        const consultation = await unwrap(api.POST("/api/v1/consultations", { body: { patient_id: ctx.patient_id, doctor_language: "en", patient_language: "en", auto_detect: false, reason: "Opened from the EHR" } }));
        return `/consultations/${consultation.id}`;
      }
      if (ctx.staged_record_id) return `/integrations/staged/${ctx.staged_record_id}`;
      return "/patients";
    },
    onSuccess: (href) => router.replace(href),
  });
  const { mutate } = finish;
  useEffect(() => {
    if (code && state && !started.current) {
      started.current = true; // the state is single use: never send it twice
      mutate();
    }
  }, [code, state, mutate]);
  if (error) return <ErrorState message="The EHR did not allow the sign-in. Launch again from the EHR." />;
  if (!code || !state) return <ErrorState message="This page is opened by the EHR after sign-in." />;
  if (finish.isError) return <ErrorState message={errorMessage(finish.error)} />;
  return <p className="text-sm text-muted-foreground" role="status">Signing in and opening the patient…</p>;
}

export default function SmartCallbackPage() {
  return (
    <div className="grid max-w-xl gap-3">
      <PageHeader title="Opening from the EHR" />
      <Suspense fallback={<Skeleton className="h-10" />}><Callback /></Suspense>
    </div>
  );
}
