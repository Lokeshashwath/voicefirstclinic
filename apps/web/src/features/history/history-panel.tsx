"use client";

import { useMutation } from "@tanstack/react-query";
import { BookOpenText, Loader2, MessageSquareQuote, Search } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { api, errorMessage, unwrap, type Schemas } from "@/lib/api/client";

type Ref = Schemas["RecordRef"];
type Item = Schemas["SummaryItem"];

const SUGGESTED = [
  "What medications is this patient currently taking?",
  "What was the previous diagnosis?",
  "Does the patient have any documented allergies?",
  "Summarize the last three consultations.",
];

const SECTIONS: { key: keyof Schemas["HistorySummaryOut"]; title: string }[] = [
  { key: "allergies", title: "Known allergies" },
  { key: "current_medications", title: "Current medications" },
  { key: "diagnoses", title: "Diagnoses" },
  { key: "consultations", title: "Previous consultations" },
  { key: "investigations", title: "Investigations" },
  { key: "hospitalizations", title: "Hospitalizations" },
  { key: "timeline", title: "Clinical timeline" },
];

function SourceChip({ source }: { source: Ref }) {
  const chip = (
    <Badge variant="outline" className="text-[10px]" title={source.quote ? `“${source.quote}”` : source.title}>
      {source.title}
    </Badge>
  );
  return source.href ? <Link href={source.href} className="hover:underline">{chip}</Link> : chip;
}

export function HistoryPanel({ patientId }: { patientId: string }) {
  const [question, setQuestion] = useState("");
  const summary = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/patients/{patient_id}/history/summary", { params: { path: { patient_id: patientId } } })),
  });
  const ask = useMutation({
    mutationFn: (q: string) => unwrap(api.POST("/api/v1/patients/{patient_id}/history/ask", {
      params: { path: { patient_id: patientId } }, body: { question: q },
    })),
  });
  const submit = (q: string) => { if (q.trim().length >= 3) { setQuestion(q); ask.mutate(q.trim()); } };

  return (
    <div className="grid gap-3" data-testid="history-panel">
      <Card size="sm">
        <CardHeader><CardTitle className="flex items-center gap-2 text-sm"><MessageSquareQuote className="size-4 text-primary" aria-hidden="true" /> Ask about this patient&apos;s records</CardTitle></CardHeader>
        <CardContent className="grid gap-2">
          <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); submit(question); }}>
            <label htmlFor="history-question" className="sr-only">Question about the patient&apos;s records</label>
            <Input id="history-question" value={question} onChange={(e) => setQuestion(e.target.value)} maxLength={500}
              placeholder="e.g. What medications is this patient currently taking?" />
            <Button type="submit" disabled={ask.isPending || question.trim().length < 3}>
              {ask.isPending ? <Loader2 className="animate-spin" aria-hidden="true" /> : <Search aria-hidden="true" />} Ask
            </Button>
          </form>
          <div className="flex flex-wrap gap-1.5">
            {SUGGESTED.map((s) => (
              <Button key={s} size="xs" variant="outline" onClick={() => submit(s)} disabled={ask.isPending}>{s}</Button>
            ))}
          </div>
          <p className="text-xs text-muted-foreground">Answers come only from this patient&apos;s records, with a citation for every statement. Anything that cannot be verified is left out.</p>
          {ask.isError ? <Alert variant="destructive"><AlertDescription>{errorMessage(ask.error)}</AlertDescription></Alert> : null}
          {ask.data ? (
            <div className="grid gap-2 rounded-md border bg-muted/30 p-3" data-testid="history-answer">
              {ask.data.ai_meta?.is_mock ? <Badge variant="outline" className="w-fit">AI: development mock</Badge> : null}
              {ask.data.not_found ? <p className="text-sm font-medium">{ask.data.message}</p> : (
                <ul className="grid gap-1.5">
                  {ask.data.statements.map((s, i) => (
                    <li key={i} className="text-sm">
                      {s.text}
                      <span className="ml-1 inline-flex flex-wrap gap-1 align-middle">{s.citations.map((c, j) => <SourceChip key={j} source={c} />)}</span>
                    </li>
                  ))}
                </ul>
              )}
              {ask.data.dropped_unverified ? (
                <p className="text-xs text-muted-foreground">{ask.data.dropped_unverified} statement(s) left out because their citations could not be verified.</p>
              ) : null}
            </div>
          ) : null}
        </CardContent>
      </Card>

      <Card size="sm">
        <CardHeader className="flex flex-row items-center justify-between gap-2">
          <CardTitle className="flex items-center gap-2 text-sm"><BookOpenText className="size-4 text-primary" aria-hidden="true" /> History summary</CardTitle>
          <Button size="sm" variant="outline" onClick={() => summary.mutate()} disabled={summary.isPending}>
            {summary.isPending ? "Summarizing…" : summary.data ? "Refresh" : "Summarize history"}
          </Button>
        </CardHeader>
        <CardContent className="grid gap-3">
          {summary.isError ? <Alert variant="destructive"><AlertDescription>{errorMessage(summary.error)}</AlertDescription></Alert> : null}
          {!summary.data ? <p className="text-xs text-muted-foreground">Builds a summary from the patient&apos;s records. Every item links to its source.</p> : (
            <div className="grid gap-3 sm:grid-cols-2" data-testid="history-summary">
              {SECTIONS.map(({ key, title }) => {
                const items = summary.data[key] as Item[];
                return (
                  <section key={key} className="rounded-md border bg-background p-2.5" aria-label={title}>
                    <h3 className="mb-1 text-xs font-semibold text-primary">{title}</h3>
                    {items.length === 0 ? <p className="text-xs text-muted-foreground">Nothing recorded</p> : (
                      <ul className="grid gap-1">
                        {items.map((it, i) => (
                          <li key={i} className="text-sm">{it.text} <span className="inline-flex gap-1 align-middle">{it.sources.map((s, j) => <SourceChip key={j} source={s} />)}</span></li>
                        ))}
                      </ul>
                    )}
                  </section>
                );
              })}
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
