"use client";

/** A translator conversation linked to a patient shows which record it is saved in. */
import { useQuery } from "@tanstack/react-query";
import { UserRound } from "lucide-react";
import Link from "next/link";

import { api, unwrap } from "@/lib/api/client";

/** On a conversation's page: which record it is saved in, with a way back. */
export function ConversationPatientLink({ sessionId }: { sessionId: string }) {
  const session = useQuery({
    queryKey: ["translation-session", sessionId],
    queryFn: () => unwrap(api.GET("/api/v1/translation/sessions/{session_id}", {
      params: { path: { session_id: sessionId } } })),
  });
  const patientId = session.data?.patient_id ?? null;
  const patient = useQuery({
    queryKey: ["patient", patientId],
    enabled: !!patientId,
    queryFn: () => unwrap(api.GET("/api/v1/patients/{patient_id}", { params: { path: { patient_id: patientId ?? "" } } })),
  });
  if (!patientId) return null;
  return (
    <Link href={`/patients/${patientId}`}
      className="ml-auto inline-flex items-center gap-1.5 rounded-md border bg-background px-2.5 py-1 text-sm hover:bg-muted">
      <UserRound className="size-4 text-primary" aria-hidden="true" />
      <span>Saved to {patient.data ? <><span className="font-medium">{patient.data.full_name}</span>
        <span className="text-muted-foreground"> · {patient.data.mrn}</span></> : "the patient's record"}</span>
    </Link>
  );
}
