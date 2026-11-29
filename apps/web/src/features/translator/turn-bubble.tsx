"use client";

import { AlertTriangle, Check, ChevronDown, Loader2, Pencil, Pill, Volume2, X } from "lucide-react";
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
  /** The translation is shown; its meaning check (confidence) is still running. */
  checking?: boolean;
}

const BAND_STYLE: Record<string, { label: string; dot: string }> = {
  high: { label: "High confidence", dot: "bg-success" },
  medium: { label: "Medium confidence", dot: "bg-warning" },
  low: { label: "Low confidence: please confirm", dot: "bg-destructive" },
};

/** Confidence of a translation. Compact: high confidence is a green dot (label for screen readers and on
 * hover); medium and low always show their words, because they need the doctor's attention. */
export function ConfidenceChip({ band, compact = false }: { band: string; compact?: boolean }) {
  const style = BAND_STYLE[band] ?? BAND_STYLE.medium!;
  const quiet = compact && band === "high";
  return (
    <span className="inline-flex items-center gap-1.5 text-xs font-medium" data-testid="confidence"
      title={style.label}>
      <span className={cn("size-2 shrink-0 rounded-full", style.dot)} aria-hidden="true" />
      <span className={cn(quiet && "sr-only", band === "low" && "text-destructive")}>{style.label}</span>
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

  const [open, setOpen] = useState(false); // details: full original, target language
  const busy = turn.status === "processing" || turn.status === "recording";
  // The doctor's correction wins; else the clean line (fillers out), with the line as heard one click away
  const [asHeard, setAsHeard] = useState(false);
  const cleaned = !!t && !t.corrected_text && !!t.clean_text;
  const original = t ? (t.corrected_text ?? (cleaned && !asHeard ? t.clean_text : null) ?? t.text) : null;
  const cleanToggle = cleaned ? (
    <button type="button" onClick={() => setAsHeard((v) => !v)} data-testid="clean-toggle"
      className="ml-1.5 rounded px-1 text-[11px] font-medium text-muted-foreground underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-ring"
      title={asHeard ? "Show the cleaned line (fillers and repeats taken out)" : "Show exactly what was heard"}>
      {asHeard ? "as heard · show cleaned" : "cleaned · show as heard"}
    </button>
  ) : null;
  const textOnly = !!tr && !turn.audioUrl && !hasVoice(tr.target_language);

  return (
    <li className={cn("flex min-w-0", isPatient ? "justify-end" : "justify-start")} data-testid={`turn-${turn.speaker}`}>
      <article
        aria-label={`${who} turn`}
        className={cn(
          "group w-full min-w-0 max-w-3xl rounded-lg border px-3 py-2 shadow-xs",
          isPatient ? "border-patient/25 bg-patient-soft" : turn.speaker === "doctor" ? "border-doctor/20 bg-doctor-soft" : "bg-card",
          tr?.confidence_band === "low" && "border-destructive/40",
          highlighted && "ring-2 ring-primary",
        )}
        data-highlighted={highlighted || undefined}
      >
        <div className="flex items-start gap-2">
          <span className={cn("mt-0.5 shrink-0 rounded px-1.5 py-0.5 text-[11px] font-semibold",
            isPatient ? "bg-card text-patient-ink" : turn.speaker === "doctor" ? "bg-card text-doctor-ink" : "bg-muted text-foreground")}>
            {who}
          </span>

          <div className="min-w-0 flex-1">
            {turn.status === "error" ? (
              <p role="alert" className="text-sm text-destructive">{turn.error}</p>
            ) : null}

            {/* What the listener needs: the translation (or, with no translation, what was said) */}
            {tr ? (
              editing ? (
                <div className="grid gap-2">
                  <label htmlFor={`edit-${tr.id}`} className="sr-only">Corrected translation</label>
                  <Textarea id={`edit-${tr.id}`} value={draft} onChange={(e) => setDraft(e.target.value)} rows={2}
                    lang={tr.target_language} autoFocus />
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
                <p className="text-[15px] font-medium leading-snug" lang={tr.target_language}
                  dir={textDir(tr.target_language)} data-testid="translated-text">
                  {tr.corrected_text ?? tr.translated_text}
                </p>
              )
            ) : !t && turn.partial && turn.status !== "error" ? (
              <p className="text-sm text-muted-foreground" lang={turn.partialLanguage ?? undefined}
                dir={turn.partialLanguage ? textDir(turn.partialLanguage) : undefined} data-testid="live-caption">
                {turn.partial}
                <span className="ml-2 text-xs italic">(live caption, may change)</span>
              </p>
            ) : null}

            {/* What was actually said: one small line (full text in the details); always kept */}
            {t && original ? (
              tr ? (
                <p className={cn("mt-0.5 text-xs text-muted-foreground", !open && "truncate")}>
                  <span className="mr-1 font-medium">
                    {shortLanguage(t.language)}{t.input_mode === "text" ? " · typed" : ""}:
                  </span>
                  <span lang={t.language} dir={textDir(t.language)} data-testid="original-text">{original}</span>
                  {cleanToggle}
                </p>
              ) : (
                <p className="text-[15px] leading-snug">
                  <span lang={t.language} dir={textDir(t.language)} data-testid="original-text">{original}</span>
                  {cleanToggle}
                </p>
              )
            ) : null}

            {/* Never hidden: anything the doctor must check */}
            {t?.medicine_checks?.length ? (
              <ul className="mt-1 space-y-0.5" aria-label="Medicine names to confirm" data-testid="medicine-checks">
                {t.medicine_checks.map((m) => (
                  <li key={m.heard} className="flex items-start gap-1.5 text-xs font-medium text-warning-ink">
                    <AlertTriangle className="mt-0.5 size-3 shrink-0" aria-hidden="true" />
                    <span>Heard &ldquo;{m.heard}&rdquo;: did the speaker mean <strong>{m.known}</strong>? Please confirm.</span>
                  </li>
                ))}
              </ul>
            ) : null}
            {tr && turn.checking ? (
              <p className="mt-1 inline-flex items-center gap-1.5 text-xs text-muted-foreground" data-testid="confidence-checking">
                <Loader2 className="size-3 animate-spin" aria-hidden="true" /> Checking meaning…
              </p>
            ) : tr && tr.confidence_band !== "high" ? (
              <div className="mt-1"><ConfidenceChip band={tr.confidence_band} /></div>
            ) : null}
            {tr && tr.warnings.length > 0 ? (
              <ul className="mt-1 grid gap-0.5" aria-label="Translation warnings">
                {tr.warnings.map((w) => (
                  <li key={w.code} className={cn("flex items-start gap-1.5 rounded px-1.5 py-0.5 text-xs",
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
              <p className="mt-1 flex flex-wrap items-center gap-1 text-xs">
                <Pill className="size-3.5 text-primary" aria-hidden="true" />
                <span className="text-muted-foreground">Medicines and doses mentioned:</span>
                {drugsAndDoses.map((p) => <Badge key={`${p.kind}-${p.text}`} variant="outline">{p.text}</Badge>)}
              </p>
            ) : null}
            {tr?.corrected_text && !editing ? (
              <details className="mt-1 text-xs text-muted-foreground">
                <summary>Corrected by doctor · show machine translation</summary>
                <p lang={tr.target_language} dir={textDir(tr.target_language)}>{tr.translated_text}</p>
              </details>
            ) : null}
            {open && tr ? (
              <p className="mt-1 text-xs text-muted-foreground">
                Translated to {shortLanguage(tr.target_language)}
                {t?.language_confidence != null
                  ? ` · language detected at ${Math.round(t.language_confidence * 100)}%`
                  : ""}
              </p>
            ) : null}
          </div>

          {/* Status, confidence and the actions (shown on hover or keyboard focus, or with details open) */}
          <div className="flex max-w-[50%] shrink-0 flex-col items-end gap-1">
            <div className="flex flex-wrap items-center justify-end gap-1.5">
              {busy ? (
                <span className="inline-flex items-center gap-1 text-xs text-muted-foreground">
                  <Loader2 className="size-3 animate-spin" aria-hidden="true" />
                  {turn.status === "recording" ? "Listening…" : "Translating…"}
                </span>
              ) : null}
              {inferred ? (
                <Badge variant="outline" title="Hands-free mode: the speaker was inferred from the language. Check it.">
                  speaker from language
                </Badge>
              ) : null}
              {t?.is_mock || tr?.is_mock ? <Badge variant="outline">mock</Badge> : null}
              {textOnly && tr ? (
                <Badge variant="outline" data-testid="text-only"
                  title={`No spoken playback in ${shortLanguage(tr.target_language)}. Show or read this out.`}>
                  Text only
                  <span className="sr-only">
                    : no spoken playback in {shortLanguage(tr.target_language)}. Show or read this out.
                  </span>
                </Badge>
              ) : null}
              {tr && !turn.checking && tr.confidence_band === "high" ? <ConfidenceChip band="high" compact /> : null}
            </div>
            {tr && !editing ? (
              <div className={cn("flex items-center gap-0.5 transition-opacity",
                !open && "opacity-0 group-focus-within:opacity-100 group-hover:opacity-100 [@media(hover:none)]:opacity-100")}>
                {turn.audioUrl ? (
                  <Button size="icon-sm" variant="ghost" aria-label="Replay" title="Replay"
                    onClick={() => onReplay(turn.audioUrl!)}>
                    <Volume2 aria-hidden="true" />
                  </Button>
                ) : null}
                <Button size="icon-sm" variant="ghost" aria-label="Correct" title="Correct the translation"
                  onClick={() => {
                    setDraft(tr.corrected_text ?? tr.translated_text);
                    setEditing(true);
                  }}>
                  <Pencil aria-hidden="true" />
                </Button>
                <Button size="icon-sm" variant="ghost" aria-expanded={open}
                  aria-label={open ? "Hide details" : "Show details"} title={open ? "Hide details" : "Show details"}
                  onClick={() => setOpen((v) => !v)}>
                  <ChevronDown className={cn("transition-transform", open && "rotate-180")} aria-hidden="true" />
                </Button>
              </div>
            ) : null}
          </div>
        </div>
      </article>
    </li>
  );
}
