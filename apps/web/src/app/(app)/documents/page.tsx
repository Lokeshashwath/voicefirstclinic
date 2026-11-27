"use client";

import { PageHeader } from "@/components/page-header";
import { Card, CardContent } from "@/components/ui/card";
import { DocumentList } from "@/features/documents/document-list";

export default function DocumentsPage() {
  return (
    <div className="grid max-w-5xl gap-4">
      <PageHeader title="Medical Documents" description="Approved clinical documents. Files are encrypted at rest; every download is logged." />
      <Card><CardContent><DocumentList /></CardContent></Card>
    </div>
  );
}
