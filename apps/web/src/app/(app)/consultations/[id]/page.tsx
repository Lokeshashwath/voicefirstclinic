"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, FilePlus2, Pause, Play, ShieldAlert, Square } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";

import { ErrorState } from "@/components/page-header";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { ageSex, LANGUAGE_LABEL } from "@/features/patients/mapping";
import { HistoryPanel } from "@/features/history/history-panel";
import { RxEditor } from "@/features/prescriptions/rx-editor";
import { NewPrescriptionButton } from "@/features/prescriptions/rx-list";
import { NoteEditor } from "@/features/scribe/note-editor";
import { ConsentPanel } from "@/features/translator/consent-panel";
import { Conversation } from "@/features/translator/live-session";
import type { TurnView } from "@/features/translator/turn-bubble";
import { api, errorMessage, unwrap, type Schemas } from "@/lib/api/client";
import { useAuth } from "@/lib/auth/auth-provider";
import type { SpeakerRole } from "@/lib/ws/translation-socket";

type Consultation = Schemas["ConsultationOut"];

const CAPTURE_STATUS: Record<string, string> = { in_progress: "active", paused: "paused", completed: "ended" };

function PatientHeader({ c }: { c: Consultation }) {
  const p = c.patient;
  if (!p) return null;
  return (
    <Card size="sm">
      <CardContent className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <div>
          <Link href={`/patients/${p.id}`} className="text-lg font-semibold hover:underline">{p.full_name}</Link>
          <div className="text-xs text-muted-foreground">
            <span className="font-mono">{p.mrn}</span> · {ageSex({ age_years: p.age_years, gender: p.gender })} ·{" "}
            {LANGUAGE_LABEL[p.preferred_language] ?? p.preferred_language}
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-1.5" aria-label="Allergies">
          <ShieldAlert className={p.allergies.length ? "size-4 text-destructive" : "size-4 text-muted-foreground"} aria-hidden="true" />
          {p.allergies.length ? p.allergies.map((a) => <Badge key={a} variant="destructive">{a}</Badge>) : (
            <span className="text-xs text-muted-foreground">No allergies recorded</span>
          )}
        </div>
        <div className="ml-auto flex items-center gap-2 text-xs">
          <Badge variant="secondary" data-testid="consultation-status">{c.status.replace("_", " ")}</Badge>
          <span className="text-muted-foreground">
            {c.features.includes("translation")
              ? `Doctor ${LANGUAGE_LABEL[c.doctor_language]} ↔ Patient ${LANGUAGE_LABEL[c.patient_language]}`
              : `Scribe only · ${LANGUAGE_LABEL[c.doctor_language]}`}
          </span>
        </div>
      </CardContent>
    </Card>
  );
}

function Capture({ c, highlightIds }: { c: Consultation; highlightIds: string[] }) {
  const qc = useQueryClient();
  const sid = c.translation_session_id!;
  const session = useQuery({
    queryKey: ["translation-session", sid],
    queryFn: () => unwrap(api.GET("/api/v1/translation/sessions/{session_id}", { params: { path: { session_id: sid } } })),
  });
  // Loaded once per consultation status: the live view owns the turns while recording, so a background
  // refetch must not remount it. Status changes invalidate this query (see `refresh`).
  const history = useQuery({
    queryKey: ["translation-transcript", sid],
    queryFn: () => unwrap(api.GET("/api/v1/translation/sessions/{session_id}/transcript", { params: { path: { session_id: sid } } })),
    staleTime: Infinity,
    refetchOnWindowFocus: false,
  });
  // Wait for a refetch after a status change, so the remounted view starts from the fresh transcript.
  if (session.isPending || history.isPending || history.isFetching) return <Skeleton className="h-64" />;
  if (session.isError || history.isError) return <ErrorState message="Could not load the consultation transcript." />;
  return (
    <Conversation
      key={`${sid}-${c.status}-${history.dataUpdatedAt}`}
      session={session.data}
      embedded
      statusOverride={CAPTURE_STATUS[c.status]}
      highlightIds={highlightIds}
      initialTurns={history.data.map((t): TurnView => ({
        key: t.transcript.id, speaker: t.transcript.speaker_role as SpeakerRole, status: "done",
        transcript: t.transcript, translation: t.translation ?? undefined, audioUrl: t.audio_url,
      }))}
      onSessionChange={(s) => qc.setQueryData(["translation-session", sid], s)}
    />
  );
}

function ConsultationPrescription({ consultationId, patientId }: { consultationId: string; patientId: string }) {
  const qc = useQueryClient();
  const list = useQuery({
    queryKey: ["prescriptions", { consultationId }],
    queryFn: () => unwrap(api.GET("/api/v1/prescriptions", { params: { query: { consultation_id: consultationId } } })),
  });
  if (list.isPending) return <Skeleton className="h-40" />;
  if (list.isError) return <ErrorState message={errorMessage(list.error)} onRetry={() => void list.refetch()} />;
  const current = list.data.find((rx) => rx.status === "draft") ?? list.data.find((rx) => rx.status === "approved");
  if (!current) {
    return (
      <Card size="sm">
        <CardContent className="grid gap-2 text-sm">
          <p>No prescription for this consultation yet.</p>
          <div className="flex flex-wrap items-center gap-2">
            <NewPrescriptionButton patientId={patientId} consultationId={consultationId}
              onCreated={() => void qc.invalidateQueries({ queryKey: ["prescriptions", { consultationId }] })} />
          </div>
        </CardContent>
      </Card>
    );
  }
  return <RxEditor key={current.id} rxId={current.id} />;
}

export default function ConsultationWorkspace() {
  const { id } = useParams<{ id: string }>();
  const qc = useQueryClient();
  const { can } = useAuth();
  const [highlight, setHighlight] = useState<string[]>([]);
  const q = useQuery({
    queryKey: ["consultation", id],
    queryFn: () => unwrap(api.GET("/api/v1/consultations/{consultation_id}", { params: { path: { consultation_id: id } } })),
  });
  const refresh = (c?: Consultation) => {
    if (c) qc.setQueryData(["consultation", id], c);
    void qc.invalidateQueries({ queryKey: ["consultation", id] });
    void qc.invalidateQueries({ queryKey: ["translation-session"] });
    void qc.invalidateQueries({ queryKey: ["translation-transcript"] }); // remounted capture view needs fresh turns
  };
  const transition = useMutation({
    mutationFn: (action: "start" | "pause" | "resume") => {
      const path = `/api/v1/consultations/{consultation_id}/${action}` as "/api/v1/consultations/{consultation_id}/start";
      return unwrap(api.POST(path, { params: { path: { consultation_id: id } } }));
    },
    onSuccess: refresh,
  });
  const stop = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/consultations/{consultation_id}/stop", {
      params: { path: { consultation_id: id } }, body: { generate_note: true } })),
    onSuccess: (r) => refresh(r.consultation),
  });
  const generate = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/scribe/generate", { body: { consultation_id: id } })),
    onSuccess: () => refresh(),
  });

  if (q.isPending) return <Skeleton className="h-96" />;
  if (q.isError) return <ErrorState message={errorMessage(q.error)} onRetry={() => void q.refetch()} />;
  const c = q.data;
  const note = [...c.notes].reverse().find((n) => n.status !== "amended") ?? c.notes.at(-1);
  const err = transition.error ?? stop.error ?? generate.error;

  return (
    <div className="grid gap-3">
      <Link href="/consultations" className="inline-flex w-fit items-center gap-1 text-sm text-primary hover:underline">
        <ArrowLeft className="size-4" aria-hidden="true" /> Consultations
      </Link>
      <PatientHeader c={c} />
      {err ? <Alert variant="destructive"><AlertDescription>{errorMessage(err)}</AlertDescription></Alert> : null}

      {c.status === "scheduled" && c.consent_missing.length > 0 ? (
        <ConsentPanel
          patientLanguage={c.patient_language}
          submit={({ granted, language, witness }) => unwrap(api.POST("/api/v1/consultations/{consultation_id}/consent", {
            params: { path: { consultation_id: id } },
            body: { granted, language_presented: language, method: "verbal_witnessed", witness_name: witness },
          }))}
          onRecorded={(r) => refresh(r as Consultation)}
        />
      ) : c.status === "scheduled" ? (
        <Card className="mx-auto w-full max-w-xl">
          <CardHeader>
            <CardTitle>Ready to start</CardTitle>
            <CardDescription>Consent is recorded. Starting enables recording; speak naturally and stop when done.</CardDescription>
          </CardHeader>
          <CardContent>
            <Button size="lg" onClick={() => transition.mutate("start")} disabled={transition.isPending || !can("consultation:conduct")}>
              <Play aria-hidden="true" /> Start consultation
            </Button>
          </CardContent>
        </Card>
      ) : (
        <div className="grid gap-3 lg:grid-cols-12">
          <div className="grid content-start gap-3 lg:col-span-7">
            {c.status !== "completed" ? (
              <Card size="sm">
                <CardContent className="flex flex-wrap gap-2">
                  {c.status === "in_progress" ? (
                    <Button variant="outline" onClick={() => transition.mutate("pause")} disabled={transition.isPending}>
                      <Pause aria-hidden="true" /> Pause
                    </Button>
                  ) : (
                    <Button variant="outline" onClick={() => transition.mutate("resume")} disabled={transition.isPending}>
                      <Play aria-hidden="true" /> Resume
                    </Button>
                  )}
                  <Button onClick={() => stop.mutate()} disabled={stop.isPending}>
                    <Square aria-hidden="true" /> {stop.isPending ? "Stopping…" : "Stop & draft note"}
                  </Button>
                </CardContent>
              </Card>
            ) : null}
            <Capture c={c} highlightIds={highlight} />
          </div>
          <aside className="content-start lg:col-span-5" aria-label="Clinical documents">
            <Tabs defaultValue="note">
              <TabsList>
                <TabsTrigger value="note">Clinical note</TabsTrigger>
                <TabsTrigger value="prescription">Prescription</TabsTrigger>
                <TabsTrigger value="history">History</TabsTrigger>
              </TabsList>
              <TabsContent value="note" className="grid gap-3">
                {note ? (
                  <NoteEditor key={note.id} noteId={note.id} onSelectSources={setHighlight} />
                ) : c.status === "completed" && can("note:edit") ? (
                  <Card size="sm">
                    <CardContent className="grid gap-2 text-sm">
                      <p>No note yet for this consultation.</p>
                      <Button onClick={() => generate.mutate()} disabled={generate.isPending}>
                        <FilePlus2 aria-hidden="true" /> Draft note from transcript
                      </Button>
                    </CardContent>
                  </Card>
                ) : (
                  <p className="text-sm text-muted-foreground">
                    The note is drafted from the transcript when you stop the consultation.
                  </p>
                )}
              </TabsContent>
              <TabsContent value="history"><HistoryPanel patientId={c.patient_id} /></TabsContent>
              <TabsContent value="prescription">
                <ConsultationPrescription consultationId={c.id} patientId={c.patient_id} />
              </TabsContent>
            </Tabs>
          </aside>
        </div>
      )}
    </div>
  );
}
