"use client";

import { useQuery } from "@tanstack/react-query";
import { Pencil, ShieldAlert } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";

import { ErrorState } from "@/components/page-header";
import { Badge } from "@/components/ui/badge";
import { buttonVariants } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { ConsultationTable } from "@/features/consultations/consultation-table";
import { StartConsultationButton } from "@/features/consultations/start-consultation";
import { Admissions } from "@/features/discharge/admissions";
import { DocumentList } from "@/features/documents/document-list";
import { HistoryPanel } from "@/features/history/history-panel";
import { PatientPrivacy } from "@/features/privacy/patient-privacy";
import { MergePatientButton } from "@/features/patients/merge-patient";
import { AllergyList, ConditionList, MedicationList } from "@/features/patients/clinical-lists";
import { NewPrescriptionButton, PrescriptionList } from "@/features/prescriptions/rx-list";
import { ageSex, LANGUAGE_LABEL } from "@/features/patients/mapping";
import { api, ApiError, errorMessage, unwrap, type Schemas } from "@/lib/api/client";
import { useAuth } from "@/lib/auth/auth-provider";

const EVENT_LABEL: Record<string, string> = {
  patient_registered: "Registered",
  allergy_recorded: "Allergy recorded",
  condition_recorded: "Condition recorded",
  medication_recorded: "Medication recorded",
};

function Row({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="grid grid-cols-3 gap-2 py-1.5 text-sm">
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="col-span-2">{value || <span className="text-muted-foreground">Not recorded</span>}</dd>
    </div>
  );
}

function AllergyBanner({ patientId }: { patientId: string }) {
  const { data } = useQuery({
    queryKey: ["patient", patientId, "allergies"],
    queryFn: () =>
      unwrap(api.GET("/api/v1/patients/{patient_id}/allergies", { params: { path: { patient_id: patientId } } })),
  });
  const active = (data ?? []).filter((a) => a.clinical_status === "active" && a.verification_status !== "refuted");
  return (
    <div className="flex flex-wrap items-center gap-2" aria-label="Allergies">
      <ShieldAlert className={active.length ? "size-4 text-destructive" : "size-4 text-muted-foreground"} aria-hidden="true" />
      {data === undefined ? (
        <span className="text-sm text-muted-foreground">Loading allergies…</span>
      ) : active.length ? (
        active.map((a) => (
          <Badge key={a.id} variant="destructive">
            {a.substance_text}
            {a.severity !== "unknown" ? ` (${a.severity})` : ""}
          </Badge>
        ))
      ) : (
        <span className="text-sm text-muted-foreground">No allergies recorded</span>
      )}
    </div>
  );
}

function Overview({ p }: { p: Schemas["PatientOut"] }) {
  const addr = p.address
    ? [p.address.line1, p.address.line2, p.address.city, p.address.district, p.address.state, p.address.pincode]
        .filter(Boolean)
        .join(", ")
    : "";
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <Card>
        <CardHeader><CardTitle>Demographics</CardTitle></CardHeader>
        <CardContent>
          <dl>
            <Row label="Date of birth" value={p.date_of_birth} />
            <Row label="Age" value={p.age_years !== null ? `${p.age_is_estimated ? "approx. " : ""}${p.age_years} years` : ""} />
            <Row label="Preferred language" value={LANGUAGE_LABEL[p.preferred_language]} />
            <Row label="Identifiers" value={p.identifiers.map((i) => `${i.system.replace("_", " ")}: ${i.value}`).join("; ")} />
          </dl>
        </CardContent>
      </Card>
      <Card>
        <CardHeader><CardTitle>Contact</CardTitle></CardHeader>
        <CardContent>
          <dl>
            <Row label="Phone" value={p.phone} />
            <Row label="Email" value={p.email} />
            <Row label="Address" value={addr} />
            <Row label="Emergency contact" value={p.emergency_contact
              ? `${p.emergency_contact.name}${p.emergency_contact.relation ? ` (${p.emergency_contact.relation})` : ""} · ${p.emergency_contact.phone}`
              : ""} />
          </dl>
        </CardContent>
      </Card>
      <Card className="lg:col-span-2">
        <CardHeader><CardTitle>Medical history (as reported)</CardTitle></CardHeader>
        <CardContent className="text-sm whitespace-pre-wrap">
          {p.medical_history_summary || <span className="text-muted-foreground">Not recorded</span>}
        </CardContent>
      </Card>
    </div>
  );
}

function Timeline({ patientId }: { patientId: string }) {
  const q = useQuery({
    queryKey: ["patient", patientId, "timeline"],
    queryFn: () => unwrap(api.GET("/api/v1/patients/{patient_id}/timeline", { params: { path: { patient_id: patientId } } })),
  });
  if (q.isPending) return <Skeleton className="h-24" />;
  if (q.isError) return <ErrorState message={errorMessage(q.error)} onRetry={() => void q.refetch()} />;
  return (
    <ol className="relative grid gap-3 border-l pl-4">
      {q.data.map((e) => (
        <li key={`${e.resource_type}-${e.resource_id}`} className="text-sm">
          <span className="absolute -left-1.5 mt-1.5 size-3 rounded-full border-2 border-background bg-primary" aria-hidden="true" />
          <div className="font-medium">{EVENT_LABEL[e.type] ?? e.type}</div>
          <div className="text-muted-foreground">
            {e.type === "patient_registered" ? "" : `${e.title} · `}
            {new Date(e.at).toLocaleString("en-IN")}
          </div>
        </li>
      ))}
    </ol>
  );
}

function PatientConsultations({ patientId }: { patientId: string }) {
  const q = useQuery({
    queryKey: ["consultations", { patientId }],
    queryFn: () => unwrap(api.GET("/api/v1/consultations", { params: { query: { patient_id: patientId } } })),
  });
  if (q.isPending) return <Skeleton className="h-24" />;
  if (q.isError) return <ErrorState message={errorMessage(q.error)} onRetry={() => void q.refetch()} />;
  return <ConsultationTable rows={q.data} showPatient={false} />;
}

function AccessHistory({ patientId }: { patientId: string }) {
  const q = useQuery({
    queryKey: ["patient", patientId, "access-history"],
    queryFn: () =>
      unwrap(api.GET("/api/v1/patients/{patient_id}/access-history", { params: { path: { patient_id: patientId } } })),
  });
  if (q.isPending) return <Skeleton className="h-24" />;
  if (q.isError) return <ErrorState message={errorMessage(q.error)} onRetry={() => void q.refetch()} />;
  return (
    <ul className="divide-y rounded-lg border bg-background text-sm">
      {q.data.map((e, i) => (
        <li key={i} className="flex flex-wrap justify-between gap-2 p-2.5">
          <span>
            <span className="font-medium">{e.actor_name ?? "System"}</span> · {e.action}
            {e.outcome !== "success" ? <Badge variant="destructive" className="ml-2">{e.outcome}</Badge> : null}
          </span>
          <span className="text-muted-foreground">{new Date(e.at).toLocaleString("en-IN")}</span>
        </li>
      ))}
    </ul>
  );
}

export default function PatientProfilePage() {
  const { id } = useParams<{ id: string }>();
  const { can } = useAuth();
  const q = useQuery({
    queryKey: ["patient", id],
    queryFn: () => unwrap(api.GET("/api/v1/patients/{patient_id}", { params: { path: { patient_id: id } } })),
  });

  if (q.isPending) return <Skeleton className="h-40" />;
  if (q.isError) {
    const kept = q.error instanceof ApiError && q.error.status === 410 ? q.error.problem.extra?.merged_into_patient_id : null;
    if (typeof kept === "string") {
      return (
        <Card>
          <CardContent className="grid gap-2">
            <p className="font-medium">This record was merged into another patient.</p>
            <Link href={`/patients/${kept}`} className={buttonVariants({ className: "justify-self-start" })}>
              Open the patient record
            </Link>
          </CardContent>
        </Card>
      );
    }
    return <ErrorState message={errorMessage(q.error)} onRetry={() => void q.refetch()} />;
  }
  const p = q.data;
  const canWrite = can("patient:write");

  return (
    <div className="grid gap-4">
      <Card>
        <CardContent className="flex flex-wrap items-start justify-between gap-4">
          <div className="grid gap-2">
            <h1 className="text-xl font-semibold tracking-tight">{p.full_name}</h1>
            <div className="flex flex-wrap items-center gap-2 text-sm text-muted-foreground">
              <span className="font-mono">{p.mrn}</span>
              <span aria-hidden="true">·</span>
              <span>{ageSex(p)}</span>
              <span aria-hidden="true">·</span>
              <span>{LANGUAGE_LABEL[p.preferred_language]}</span>
            </div>
            <AllergyBanner patientId={p.id} />
          </div>
          <div className="flex flex-wrap gap-2">
            {can("consultation:conduct") ? (
              <StartConsultationButton patientId={p.id} patientLanguage={p.preferred_language} />
            ) : null}
            <NewPrescriptionButton patientId={p.id} />
            {canWrite ? (
              <Link href={`/patients/${p.id}/edit`} className={buttonVariants({ variant: "outline" })}>
                <Pencil aria-hidden="true" /> Edit
              </Link>
            ) : null}
            {can("patient:merge") && canWrite ? <MergePatientButton patient={p} /> : null}
          </div>
        </CardContent>
      </Card>

      <Tabs defaultValue="overview">
        <TabsList className="max-w-full justify-start overflow-x-auto">
          <TabsTrigger value="overview">Overview</TabsTrigger>
          <TabsTrigger value="history">History</TabsTrigger>
          {can("patient:write") ? <TabsTrigger value="privacy">Privacy</TabsTrigger> : null}
          <TabsTrigger value="consultations">Consultations</TabsTrigger>
          <TabsTrigger value="prescriptions">Prescriptions</TabsTrigger>
          <TabsTrigger value="admissions">Admissions</TabsTrigger>
          <TabsTrigger value="allergies">Allergies</TabsTrigger>
          <TabsTrigger value="conditions">Conditions</TabsTrigger>
          <TabsTrigger value="medications">Medications</TabsTrigger>
          <TabsTrigger value="timeline">Timeline</TabsTrigger>
          <TabsTrigger value="documents">Documents</TabsTrigger>
          {can("audit:read") ? <TabsTrigger value="access">Access history</TabsTrigger> : null}
        </TabsList>
        <TabsContent value="overview"><Overview p={p} /></TabsContent>
        <TabsContent value="allergies"><AllergyList patientId={p.id} canWrite={canWrite} /></TabsContent>
        <TabsContent value="conditions"><ConditionList patientId={p.id} canWrite={canWrite} /></TabsContent>
        <TabsContent value="medications"><MedicationList patientId={p.id} canWrite={canWrite} /></TabsContent>
        <TabsContent value="timeline"><Timeline patientId={p.id} /></TabsContent>
        <TabsContent value="consultations"><PatientConsultations patientId={p.id} /></TabsContent>
        <TabsContent value="history"><HistoryPanel patientId={p.id} /></TabsContent>
        {can("patient:write") ? <TabsContent value="privacy"><PatientPrivacy patientId={p.id} mrn={p.mrn} /></TabsContent> : null}
        <TabsContent value="admissions"><Admissions patientId={p.id} /></TabsContent>
        <TabsContent value="prescriptions"><PrescriptionList patientId={p.id} showPatient={false} /></TabsContent>
        <TabsContent value="documents"><DocumentList patientId={p.id} /></TabsContent>
        {can("audit:read") ? <TabsContent value="access"><AccessHistory patientId={p.id} /></TabsContent> : null}
      </Tabs>
    </div>
  );
}
