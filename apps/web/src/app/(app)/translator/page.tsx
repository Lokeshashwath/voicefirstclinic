"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { Languages } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { Field } from "@/components/form/field";
import { ErrorState, PageHeader } from "@/components/page-header";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { NativeSelect } from "@/components/ui/native-select";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { languageName, languageOptionLabel, LANGUAGES, type LanguageCode } from "@/features/translator/languages";
import { api, errorMessage, unwrap } from "@/lib/api/client";

export default function TranslatorPage() {
  const router = useRouter();
  const [doctorLanguage, setDoctorLanguage] = useState<LanguageCode>("en");
  const [patientLanguage, setPatientLanguage] = useState<"auto" | LanguageCode>("kn");
  const sessions = useQuery({
    queryKey: ["translation-sessions"],
    queryFn: () => unwrap(api.GET("/api/v1/translation/sessions")),
  });
  const coverage = useQuery({
    queryKey: ["translation-languages"],
    queryFn: () => unwrap(api.GET("/api/v1/translation/languages")),
    staleTime: 5 * 60_000,
  });
  const create = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/translation/sessions", {
      body: { doctor_language: doctorLanguage, patient_language: patientLanguage === "auto" ? null : patientLanguage },
    })),
    onSuccess: (s) => router.push(`/translator/${s.id}`),
  });

  return (
    <div className="grid max-w-5xl gap-4">
      <PageHeader
        title="Live Translator"
        description="Two-way voice translation between doctor and patient. No patient record or EHR is needed."
      />
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2"><Languages className="size-5 text-primary" aria-hidden="true" />
            New conversation</CardTitle>
          <CardDescription>The patient&apos;s consent is recorded on the next screen, before anything is recorded.</CardDescription>
        </CardHeader>
        <CardContent className="grid gap-4 sm:grid-cols-3 sm:items-end">
          <Field id="doctor-language" label="Doctor speaks">
            <NativeSelect id="doctor-language" value={doctorLanguage}
              onChange={(e) => setDoctorLanguage(e.target.value as LanguageCode)}>
              {LANGUAGES.map((l) => <option key={l.code} value={l.code}>{languageOptionLabel(l)}</option>)}
            </NativeSelect>
          </Field>
          <Field id="patient-language" label="Patient speaks">
            <NativeSelect id="patient-language" value={patientLanguage}
              onChange={(e) => setPatientLanguage(e.target.value as "auto" | LanguageCode)}>
              <option value="auto">Auto-detect</option>
              {LANGUAGES.map((l) => <option key={l.code} value={l.code}>{languageOptionLabel(l)}</option>)}
            </NativeSelect>
          </Field>
          <Button size="lg" onClick={() => create.mutate()} disabled={create.isPending}>
            {create.isPending ? "Starting…" : "Start conversation"}
          </Button>
          {create.isError ? (
            <Alert variant="destructive" className="sm:col-span-3"><AlertDescription>{errorMessage(create.error)}</AlertDescription></Alert>
          ) : null}
          {coverage.data ? (
            <p className="text-xs text-muted-foreground sm:col-span-3">
              Speech and translation by:{" "}
              {[...new Set(coverage.data.flatMap((c) => [c.asr, c.mt, c.tts]))].join(", ")}
              {coverage.data.some((c) => c.is_mock) ? " (development mocks, not real AI)" : ""}
            </p>
          ) : null}
        </CardContent>
      </Card>

      <Card>
        <CardHeader><CardTitle>Your recent conversations</CardTitle></CardHeader>
        <CardContent>
          {sessions.isPending ? <Skeleton className="h-24" /> : sessions.isError ? (
            <ErrorState message={errorMessage(sessions.error)} onRetry={() => void sessions.refetch()} />
          ) : sessions.data.length === 0 ? (
            <p className="text-sm text-muted-foreground">No conversations yet.</p>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Started</TableHead><TableHead>Doctor</TableHead><TableHead>Patient</TableHead>
                  <TableHead>Turns</TableHead><TableHead>Status</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {sessions.data.map((s) => (
                  <TableRow key={s.id}>
                    <TableCell>
                      <Link href={`/translator/${s.id}`} className="text-primary hover:underline">
                        {new Date(s.started_at).toLocaleString("en-IN")}
                      </Link>
                    </TableCell>
                    <TableCell>{languageName(s.doctor_language)}</TableCell>
                    <TableCell>{s.auto_detect ? "Auto-detect" : languageName(s.patient_language)}</TableCell>
                    <TableCell className="tabular-nums">{s.turn_count}</TableCell>
                    <TableCell><Badge variant={s.status === "active" ? "secondary" : "outline"}>{s.status}</Badge></TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
