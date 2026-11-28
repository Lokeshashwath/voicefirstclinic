"use client";

import Link from "next/link";

import { PageHeader } from "@/components/page-header";
import { Card, CardContent } from "@/components/ui/card";
import { PrescriptionList } from "@/features/prescriptions/rx-list";

export default function PrescriptionsPage() {
  return (
    <div className="grid max-w-6xl gap-4">
      <PageHeader
        title="Prescriptions"
        description={<>Start a prescription from a <Link href="/patients" className="text-primary hover:underline">patient&apos;s profile</Link> or a consultation. Nothing is valid until you sign it.</>}
      />
      <Card><CardContent><PrescriptionList /></CardContent></Card>
    </div>
  );
}
