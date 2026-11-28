"use client";

import { ArrowLeft } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";

import { PageHeader } from "@/components/page-header";
import { StagedReview } from "@/features/integrations/staged";

export default function StagedRecordPage() {
  const { id } = useParams<{ id: string }>();
  return (
    <div className="grid max-w-3xl gap-3">
      <Link href="/integrations" className="inline-flex w-fit items-center gap-1 text-sm text-primary hover:underline">
        <ArrowLeft className="size-4" aria-hidden="true" /> EHR Integrations
      </Link>
      <PageHeader title="Review EHR import" description="Link the patient, or create them after the duplicate check, then choose which items to add." />
      <StagedReview recordId={id} />
    </div>
  );
}
