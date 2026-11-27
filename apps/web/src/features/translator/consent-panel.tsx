"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { ShieldCheck } from "lucide-react";
import { useState } from "react";

import { Field } from "@/components/form/field";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { api, errorMessage, unwrap, type Schemas } from "@/lib/api/client";

import { LANGUAGES, type LanguageCode } from "./languages";

/** Shown before any recording: the notice in the patient's language, and an explicit yes/no. */
export function ConsentPanel({
  sessionId,
  patientLanguage,
  onRecorded,
}: {
  sessionId: string;
  patientLanguage: string | null;
  onRecorded: (session: Schemas["SessionOut"]) => void;
}) {
  const notices = useQuery({
    queryKey: ["consent-notice"],
    queryFn: () => unwrap(api.GET("/api/v1/translation/consent-notice")),
    staleTime: Infinity,
  });
  const [language, setLanguage] = useState<LanguageCode>((patientLanguage as LanguageCode | null) ?? "kn");
  const [witness, setWitness] = useState("");
  const record = useMutation({
    mutationFn: (granted: boolean) =>
      unwrap(api.POST("/api/v1/translation/sessions/{session_id}/consent", {
        params: { path: { session_id: sessionId } },
        body: { granted, language_presented: language, method: "verbal_witnessed", witness_name: witness || null },
      })),
    onSuccess: onRecorded,
  });
  const notice = notices.data?.find((n) => n.language === language);

  return (
    <Card className="mx-auto max-w-2xl">
      <CardHeader>
        <CardTitle className="flex items-center gap-2"><ShieldCheck className="size-5 text-primary" aria-hidden="true" />
          Patient consent</CardTitle>
        <CardDescription>
          Read this to the patient in their language before recording. Recording starts only after they agree.
        </CardDescription>
      </CardHeader>
      <CardContent className="grid gap-4">
        <div role="radiogroup" aria-label="Notice language" className="flex flex-wrap gap-2">
          {LANGUAGES.map((l) => (
            <Button key={l.code} size="sm" role="radio" aria-checked={language === l.code}
              variant={language === l.code ? "default" : "outline"} onClick={() => setLanguage(l.code)}>
              {l.native}
            </Button>
          ))}
        </div>
        {notice ? (
          <blockquote className="rounded-lg border bg-muted p-4 text-base leading-relaxed" lang={language}>
            {notice.text}
            {!notice.reviewed ? (
              <Badge variant="outline" className="mt-2 block w-fit">Draft translation, pending professional review</Badge>
            ) : null}
          </blockquote>
        ) : null}
        <Field id="consent-witness" label="Witness name" hint="Optional: staff member who witnessed verbal consent">
          <Input id="consent-witness" value={witness} onChange={(e) => setWitness(e.target.value)} />
        </Field>
        {record.isError ? (
          <Alert variant="destructive"><AlertDescription>{errorMessage(record.error)}</AlertDescription></Alert>
        ) : null}
        {record.data && record.data.consent_missing.length > 0 ? (
          <Alert>
            <AlertTitle>Consent declined</AlertTitle>
            <AlertDescription>Translation stays off, including typed messages, until the patient agrees.</AlertDescription>
          </Alert>
        ) : null}
        <div className="flex flex-wrap justify-end gap-2">
          <Button variant="outline" onClick={() => record.mutate(false)} disabled={record.isPending}>
            Patient declines
          </Button>
          <Button onClick={() => record.mutate(true)} disabled={record.isPending}>
            Patient agrees
          </Button>
        </div>
      </CardContent>
    </Card>
  );
}
