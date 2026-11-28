import { Badge } from "@/components/ui/badge";
import type { Schemas } from "@/lib/api/client";

export type Connection = Schemas["ConnectionOut"];
export type Job = Schemas["JobOut"];

export const CONNECTOR_LABEL: Record<string, string> = {
  fhir_r4: "FHIR R4",
  rest: "REST API",
  webhook: "Webhook",
  hl7v2: "HL7 v2 (MLLP)",
};

export const AUTH_LABEL: Record<string, string> = {
  none: "None (test servers only)",
  basic: "Basic (username and password)",
  bearer: "Bearer token",
  oauth2_client_credentials: "OAuth 2.0 client credentials",
  smart_backend_services: "SMART Backend Services (private key JWT)",
  smart_app_launch: "SMART App Launch",
  hmac: "HMAC signing secret",
};

export const DOC_LABEL: Record<string, string> = {
  clinical_note: "Consultation notes",
  prescription: "Prescriptions",
  discharge_summary: "Discharge summaries",
};

export const DOC_SINGULAR: Record<string, string> = {
  clinical_note: "Consultation note",
  prescription: "Prescription",
  discharge_summary: "Discharge summary",
};

const CONNECTION_STATUS: Record<string, { label: string; variant: "default" | "secondary" | "destructive" | "outline" }> = {
  active: { label: "Active", variant: "default" },
  draft: { label: "Not tested", variant: "outline" },
  paused: { label: "Paused", variant: "secondary" },
  error: { label: "Error", variant: "destructive" },
};

export function ConnectionStatus({ status }: { status: string }) {
  const s = CONNECTION_STATUS[status] ?? { label: status, variant: "outline" as const };
  return <Badge variant={s.variant} data-testid="connection-status">{s.label}</Badge>;
}

const JOB_STATUS: Record<string, { label: string; variant: "default" | "secondary" | "destructive" | "outline" }> = {
  pending: { label: "Queued", variant: "secondary" },
  in_progress: { label: "Sending", variant: "secondary" },
  succeeded: { label: "Synced", variant: "default" },
  failed_retryable: { label: "Retrying", variant: "outline" },
  failed_permanent: { label: "Failed: action needed", variant: "destructive" },
  cancelled: { label: "Cancelled", variant: "outline" },
};

export function JobStatus({ status }: { status: string }) {
  const s = JOB_STATUS[status] ?? { label: status, variant: "outline" as const };
  return <Badge variant={s.variant} data-testid="job-status">{s.label}</Badge>;
}

export function when(value: string | null | undefined): string {
  return value ? new Date(value).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" }) : "—";
}
