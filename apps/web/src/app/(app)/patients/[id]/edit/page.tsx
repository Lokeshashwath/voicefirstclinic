"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useParams, useRouter } from "next/navigation";

import { ErrorState, PageHeader } from "@/components/page-header";
import { Skeleton } from "@/components/ui/skeleton";
import { fromPatient } from "@/features/patients/mapping";
import { PatientForm } from "@/features/patients/patient-form";
import { api, errorMessage, unwrap } from "@/lib/api/client";

export default function EditPatientPage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const queryClient = useQueryClient();
  const q = useQuery({
    queryKey: ["patient", id],
    queryFn: () => unwrap(api.GET("/api/v1/patients/{patient_id}", { params: { path: { patient_id: id } } })),
  });

  return (
    <div className="mx-auto max-w-4xl">
      <PageHeader title="Edit patient" description={q.data ? `${q.data.full_name} · ${q.data.mrn}` : undefined} />
      {q.isPending ? (
        <Skeleton className="h-96" />
      ) : q.isError ? (
        <ErrorState message={errorMessage(q.error)} onRetry={() => void q.refetch()} />
      ) : (
        <PatientForm
          mode="edit"
          patientId={id}
          initial={fromPatient(q.data)}
          onCancel={() => router.back()}
          onSaved={(p) => {
            queryClient.setQueryData(["patient", id], p);
            void queryClient.invalidateQueries({ queryKey: ["patients"] });
            router.push(`/patients/${id}`);
          }}
        />
      )}
    </div>
  );
}
