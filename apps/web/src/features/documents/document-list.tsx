"use client";

import { useQuery } from "@tanstack/react-query";
import { FileDown } from "lucide-react";
import { useState } from "react";

import { ErrorState } from "@/components/page-header";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { api, errorMessage, unwrap } from "@/lib/api/client";
import { downloadFile } from "@/lib/download";

const TYPE_LABEL: Record<string, string> = {
  clinical_note_pdf: "Consultation note", prescription_pdf: "Prescription", discharge_pdf: "Discharge summary",
  lab_report: "Lab report", imaging_report: "Imaging report", consent_form: "Consent form", upload: "Upload", other: "Other",
};

export function DocumentList({ patientId }: { patientId?: string }) {
  const [error, setError] = useState<string | null>(null);
  const q = useQuery({
    queryKey: ["documents", patientId ?? "all"],
    queryFn: () => unwrap(api.GET("/api/v1/documents", { params: { query: patientId ? { patient_id: patientId } : {} } })),
  });
  if (q.isPending) return <Skeleton className="h-24" />;
  if (q.isError) return <ErrorState message={errorMessage(q.error)} onRetry={() => void q.refetch()} />;
  if (q.data.length === 0) {
    return <p className="text-sm text-muted-foreground">No documents yet. Approved notes appear here as PDFs.</p>;
  }
  return (
    <>
      {error ? <p role="alert" className="mb-2 text-sm text-destructive">{error}</p> : null}
      <Table>
        <TableHeader>
          <TableRow><TableHead>Document</TableHead><TableHead>Type</TableHead><TableHead>Created</TableHead><TableHead><span className="sr-only">Download</span></TableHead></TableRow>
        </TableHeader>
        <TableBody>
          {q.data.map((d) => (
            <TableRow key={d.id}>
              <TableCell>{d.title}{d.source_version ? <span className="text-xs text-muted-foreground"> · v{d.source_version}</span> : null}</TableCell>
              <TableCell>{TYPE_LABEL[d.document_type] ?? d.document_type}</TableCell>
              <TableCell>{new Date(d.created_at).toLocaleString("en-IN")}</TableCell>
              <TableCell className="text-right">
                <Button size="sm" variant="ghost" onClick={() => void downloadFile(`/api/v1/documents/${d.id}/download`,
                  `${d.document_type}-${d.id.slice(0, 8)}.pdf`).catch((e: unknown) => setError(errorMessage(e)))}>
                  <FileDown aria-hidden="true" /> Download
                </Button>
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </>
  );
}
