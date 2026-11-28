"use client";

import { ArrowLeft } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";

import { PageHeader } from "@/components/page-header";
import { Card, CardContent } from "@/components/ui/card";
import { NewConnectionForm } from "@/features/integrations/connection-form";

export default function NewConnectionPage() {
  const router = useRouter();
  return (
    <div className="grid max-w-2xl gap-3">
      <Link href="/integrations" className="inline-flex w-fit items-center gap-1 text-sm text-primary hover:underline">
        <ArrowLeft className="size-4" aria-hidden="true" /> EHR Integrations
      </Link>
      <PageHeader
        title="New connection"
        description="Type, address and authentication first. Then test it, review what it supports and choose what to send."
      />
      <Card><CardContent><NewConnectionForm onCreated={(c) => router.push(`/integrations/${c.id}`)} /></CardContent></Card>
    </div>
  );
}
