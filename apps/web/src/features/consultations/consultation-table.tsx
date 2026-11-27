"use client";

import Link from "next/link";

import { Badge } from "@/components/ui/badge";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { LANGUAGE_LABEL } from "@/features/patients/mapping";
import type { Schemas } from "@/lib/api/client";

const STATUS_VARIANT: Record<string, "default" | "secondary" | "outline"> = {
  in_progress: "default", paused: "secondary", completed: "outline", scheduled: "secondary", cancelled: "outline",
};

export function ConsultationTable({ rows, showPatient = true }: { rows: Schemas["ConsultationOut"][]; showPatient?: boolean }) {
  if (rows.length === 0) return <p className="text-sm text-muted-foreground">No consultations yet.</p>;
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>When</TableHead>
          {showPatient ? <TableHead>Patient</TableHead> : null}
          <TableHead>Languages</TableHead>
          <TableHead>Reason</TableHead>
          <TableHead>Status</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {rows.map((c) => (
          <TableRow key={c.id}>
            <TableCell>
              <Link href={`/consultations/${c.id}`} className="text-primary hover:underline">
                {new Date(c.started_at ?? c.created_at).toLocaleString("en-IN")}
              </Link>
            </TableCell>
            {showPatient ? (
              <TableCell>{c.patient ? `${c.patient.full_name} · ${c.patient.mrn}` : "—"}</TableCell>
            ) : null}
            <TableCell>
              {c.features.includes("translation")
                ? `${LANGUAGE_LABEL[c.doctor_language]} ↔ ${LANGUAGE_LABEL[c.patient_language]}`
                : LANGUAGE_LABEL[c.doctor_language]}
            </TableCell>
            <TableCell className="max-w-56 truncate">{c.reason ?? "—"}</TableCell>
            <TableCell><Badge variant={STATUS_VARIANT[c.status] ?? "outline"}>{c.status.replace("_", " ")}</Badge></TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}
