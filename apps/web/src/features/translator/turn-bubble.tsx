"use client";

import { AlertTriangle, Check, Loader2, Pencil, Pill, Volume2, X } from "lucide-react";
import { useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { api, errorMessage, unwrap } from "@/lib/api/client";
import { hasVoice, shortLanguage, textDir } from "@/lib/languages";
import { cn } from "@/lib/utils";
import type { TurnSpeaker, Transcript, Translation } from "@/lib/ws/translation-socket";


export interface TurnView {
  key: string;
  speaker: TurnSpeaker;
  status: "recording" | "processing" | "done" | "error";
  transcript?: Transcript;
  translation?: Translation;
  audioUrl?: string | null;
  error?: string;
  /** Live caption: the text recognised so far, while the person is still speaking. */
  partial?: string;
  partialLanguage?: string | null;
}

const BAND_STYLE: Record<string, { label: string; dot: string }> = {
  high: { label: "High confidence", dot: "bg-success" },
  medium: { label: "Medium confidence", dot: "bg-warning" },
  low: { label: "Low confidence: please confirm", dot: "bg-destructive" },
};

export function ConfidenceChip({ band }: { band: string }) {
  const style = BAND_STYLE[band] ?? BAND_STYLE.medium!;
  return (
    <span className="inline-flex items-center gap-1.5 text-xs font-medium" data-testid="confidence">
      <span className={cn("size-2 rounded-full", style.dot)} aria-hidden="true" />
      {style.label}
    </span>
  );
}

export function TurnBubble({
  turn,
  onReplay,
  onCorrected,
  highlighted = false,
}: {
  turn: TurnView;
  onReplay: (url: string) => void;
  onCorrected: (translation: Translation) => void;
  highlighted?: boolean;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState("");
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const isPatient = turn.speaker === "patient";
  const tr = turn.translation;
  const t = turn.transcript;
  const who = turn.speaker === "auto" ? "Speaker" : isPatient ? "Patient" : "Doctor";
  const inferred = t?.speaker_attribution === "language";
  const drugsAndDoses = (tr?.protected_terms ?? []).filter((p) => p.kind === "drug" || p.kind === "dose");

  async function save() {
    if (!tr) return;
    setSaving(true);
    setSaveError(null);
    try {
      const updated = await unwrap(
        api.PATCH("/api/v1/translation/translations/{translation_id}", {
          params: { path: { translation_id: tr.id } },
          body: { corrected_text: draft.trim() || null },
        }),
      );
      onCorrected(updated);
      setEditing(false);
    } catch (err) {
      setSaveError(errorMessage(err));
    } finally {
      setSaving(false);
    }
  }

  return (
    <li className={cn("flex", isPatient ? "justify-start" : "justify-end")} data-testid={`turn-${turn.speaker}`}>
      <article
        aria-label={`${who} turn`}
        className={cn(
          "w-full max-w-2xl rounded-xl border p-3 shadow-xs",
          isPatient ? "bg-background" : "border-primary/20 bg-secondary",
          tr?.confidence_band === "low" && "border-destructive/40",
          highlighted && "ring-2 ring-primary",
        )}
        data-highlighted={highlighted || undefined}
      >
        <header className="mb-1.5 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
          <span className="font-semibold text-foreground">{who}</span>
          {inferred ? (
            <Badge variant="outline" title="Hands-free mode: the speaker was inferred from the language. Check it.">
              speaker from language
            </Badge>
          ) : null}
          {t ? <span>{shortLanguage(t.language)}{t.input_mode === "text" ? " · typed" : ""}</span>
            : turn.partialLanguage ? <span>{shortLanguage(turn.partialLanguage)}</span> : null}
          {t?.is_mock || tr?.is_mock ? <Badge variant="outline">mock</Badge> : null}
          {turn.status === "processing" || turn.status === "recording" ? (
            <span className="inline-flex items-center gap-1">
              <Loader2 className="size-3 animate-spin" aria-hidden="true" />
              {turn.status === "recording" ? "Listening…" : "Translating…"}
            </span>
          ) : null}
        </header>

        {turn.status === "error" ? (
          <p role="alert" className="text-sm text-destructive">{turn.error}</p>
        ) : null}

        {t ? (
          <p className="text-sm" lang={t.language} dir={textDir(t.language)} data-testid="original-text">
            {t.corrected_text ?? t.text}
          </p>
        ) : turn.partial && turn.status !== "error" ? (
          <p className="text-sm text-muted-foreground" lang={turn.partialLanguage ?? undefined}
            dir={turn.partialLanguage ? textDir(turn.partialLanguage) : undefined} data-testid="live-caption">
            {turn.partial}
            <span className="ml-2 text-xs italic">(live caption, may change)</span>
          </p>
        ) : null}

        {tr ? (
          <div className="mt-2 border-t pt-2">
            <div className="mb-1 flex flex-wrap items-center justify-between gap-2">
              <span className="text-xs text-muted-foreground">→ {shortLanguage(tr.target_language)}</span>
              <ConfidenceChip band={tr.confidence_band} />
            </div>
            {editing ? (
              <div className="grid gap-2">
                <label htmlFor={`edit-${tr.id}`} className="sr-only">Corrected translation</label>
                <Textarea id={`edit-${tr.id}`} value={draft} onChange={(e) => setDraft(e.target.value)} rows={2}
                  lang={tr.target_language} />
                {saveError ? <p className="text-xs text-destructive">{saveError}</p> : null}
                <div className="flex justify-end gap-2">
                  <Button size="sm" variant="ghost" onClick={() => setEditing(false)}>
                    <X aria-hidden="true" /> Cancel
                  </Button>
                  <Button size="sm" onClick={() => void save()} disabled={saving}>
                    <Check aria-hidden="true" /> Save correction
                  </Button>
                </div>
              </div>
            ) : (
              <p className="text-base font-medium" lang={tr.target_language} dir={textDir(tr.target_language)}
                data-testid="translated-text">
                {tr.corrected_text ?? tr.translated_text}
              </p>
            )}
            {tr.corrected_text && !editing ? (
              <details className="mt-1 text-xs text-muted-foreground">
                <summary>Corrected by doctor · show machine translation</summary>
                <p lang={tr.target_language} dir={textDir(tr.target_language)}>{tr.translated_text}</p>
              </details>
            ) : null}

            {tr.warnings.length > 0 ? (
              <ul className="mt-2 grid gap-1" aria-label="Translation warnings">
                {tr.warnings.map((w) => (
                  <li key={w.code} className={cn("flex items-start gap-1.5 rounded-md px-2 py-1 text-xs",
                    w.severity === "high" ? "bg-destructive/10 text-destructive" : "bg-warning/15")}>
                    <AlertTriangle className="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
                    <span>
                      {w.message}
                      {w.detail ? <span className="text-muted-foreground"> ({w.detail})</span> : null}
                    </span>
                  </li>
                ))}
              </ul>
            ) : null}

            {drugsAndDoses.length > 0 ? (
              <p className="mt-2 flex flex-wrap items-center gap-1.5 text-xs">
                <Pill className="size-3.5 text-primary" aria-hidden="true" />
                <span className="text-muted-foreground">Medicines and doses mentioned:</span>
                {drugsAndDoses.map((p) => <Badge key={`${p.kind}-${p.text}`} variant="outline">{p.text}</Badge>)}
              </p>
            ) : null}

            {!editing ? (
              <div className="mt-2 flex flex-wrap gap-1">
                {turn.audioUrl ? (
                  <Button size="sm" variant="ghost" onClick={() => onReplay(turn.audioUrl!)}>
                    <Volume2 aria-hidden="true" /> Replay
                  </Button>
                ) : !hasVoice(tr.target_language) ? (
                  <Badge variant="outline" className="h-8" data-testid="text-only">
                    Text only: no spoken playback in {shortLanguage(tr.target_language)}. Show or read this out.
                  </Badge>
                ) : null}
                <Button size="sm" variant="ghost" onClick={() => {
                  setDraft(tr.corrected_text ?? tr.translated_text);
                  setEditing(true);
                }}>
                  <Pencil aria-hidden="true" /> Correct
                </Button>
              </div>
            ) : null}
          </div>
        ) : null}
      </article>
    </li>
  );
}
