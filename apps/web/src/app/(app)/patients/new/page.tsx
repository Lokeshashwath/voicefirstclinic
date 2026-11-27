"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";

import { PageHeader } from "@/components/page-header";
import { PatientForm } from "@/features/patients/patient-form";

export default function NewPatientPage() {
  const router = useRouter();
  const queryClient = useQueryClient();
  return (
    <div className="mx-auto max-w-4xl">
      <PageHeader title="Register patient" description="Required fields are marked with *." />
      <PatientForm
        mode="create"
        onCancel={() => router.back()}
        onSaved={(p) => {
          void queryClient.invalidateQueries({ queryKey: ["patients"] });
          void queryClient.invalidateQueries({ queryKey: ["dashboard"] });
          router.push(`/patients/${p.id}`);
        }}
      />
    </div>
  );
}
