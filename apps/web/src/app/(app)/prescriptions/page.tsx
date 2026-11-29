"use client";

import Link from "next/link";
import { useState } from "react";

import { PageHeader } from "@/components/page-header";
import { Card, CardContent } from "@/components/ui/card";
import { DepartmentFilter } from "@/features/admin/department-filter";
import { PrescriptionList } from "@/features/prescriptions/rx-list";

export default function PrescriptionsPage() {
  const [department, setDepartment] = useState("");
  return (
    <div className="grid max-w-6xl gap-4">
      <PageHeader
        title="Prescriptions"
        description={<>Start a prescription from a <Link href="/patients" className="text-primary hover:underline">patient&apos;s profile</Link> or a consultation. Nothing is valid until you sign it.</>}
        actions={<DepartmentFilter value={department} onChange={setDepartment} />}
      />
      <Card><CardContent><PrescriptionList departmentId={department} /></CardContent></Card>
    </div>
  );
}
