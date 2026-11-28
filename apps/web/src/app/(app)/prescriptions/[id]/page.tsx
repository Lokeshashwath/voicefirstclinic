"use client";

import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, ShieldAlert } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";

import { Badge } from "@/components/ui/badge";
import { Card, CardContent } from "@/components/ui/card";
import { RxEditor, useRx } from "@/features/prescriptions/rx-editor";
import { api, unwrap } from "@/lib/api/client";

function AllergyPin({ patientId }: { patientId: string }) {
  const { data } = useQuery({
    queryKey: ["patient", patientId, "allergies"],
    queryFn: () => unwrap(api.GET("/api/v1/patients/{patient_id}/allergies", { params: { path: { patient_id: patientId } } })),
  });
  const active = (data ?? []).filter((a) => a.clinical_status === "active" && a.verification_status !== "refuted");
  return (
    <div className="flex flex-wrap items-center gap-1.5" aria-label="Allergies">
      <ShieldAlert className={active.length ? "size-4 text-destructive" : "size-4 text-muted-foreground"} aria-hidden="true" />
      {data === undefined ? <span className="text-xs text-muted-foreground">Loading allergies…</span>
        : active.length ? active.map((a) => <Badge key={a.id} variant="destructive">{a.substance_text}</Badge>)
          : <span className="text-xs text-muted-foreground">No allergies recorded</span>}
    </div>
  );
}

export default function PrescriptionPage() {
  const { id } = useParams<{ id: string }>();
  const rx = useRx(id);
  return (
    <div className="grid max-w-4xl gap-3">
      <Link href="/prescriptions" className="inline-flex w-fit items-center gap-1 text-sm text-primary hover:underline">
        <ArrowLeft className="size-4" aria-hidden="true" /> Prescriptions
      </Link>
      {rx.data ? (
        <Card size="sm">
          <CardContent className="flex flex-wrap items-center gap-x-4 gap-y-2">
            <div>
              <Link href={`/patients/${rx.data.patient_id}`} className="text-lg font-semibold hover:underline">{rx.data.patient_name}</Link>
              <div className="font-mono text-xs text-muted-foreground">{rx.data.patient_mrn}</div>
            </div>
            <AllergyPin patientId={rx.data.patient_id} />
          </CardContent>
        </Card>
      ) : null}
      <RxEditor rxId={id} />
    </div>
  );
}
