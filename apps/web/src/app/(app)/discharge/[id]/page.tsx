"use client";

import { ArrowLeft } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";

import { Card, CardContent } from "@/components/ui/card";
import { DischargeEditor, useDischarge } from "@/features/discharge/discharge-editor";

export default function DischargePage() {
  const { id } = useParams<{ id: string }>();
  const ds = useDischarge(id);
  return (
    <div className="grid max-w-4xl gap-3">
      <Link href="/discharge" className="inline-flex w-fit items-center gap-1 text-sm text-primary hover:underline">
        <ArrowLeft className="size-4" aria-hidden="true" /> Discharge summaries
      </Link>
      {ds.data ? (
        <Card size="sm">
          <CardContent>
            <Link href={`/patients/${ds.data.patient_id}`} className="text-lg font-semibold hover:underline">{ds.data.patient_name}</Link>
            <div className="font-mono text-xs text-muted-foreground">{ds.data.patient_mrn}</div>
          </CardContent>
        </Card>
      ) : null}
      <DischargeEditor id={id} />
    </div>
  );
}
