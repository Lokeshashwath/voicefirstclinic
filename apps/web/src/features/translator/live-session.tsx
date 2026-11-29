"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowDown, ArrowLeftRight, Ear, Keyboard, Mic, MicOff, Pause, Play, Presentation, Send, Square, Stethoscope, UserRound, Volume2, VolumeX, X,
} from "lucide-react";
import Link from "next/link";
import { type ReactNode, useCallback, useEffect, useMemo, useRef, useState } from "react";

import { LanguageOptions } from "@/components/language-options";
import { ErrorState } from "@/components/page-header";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Kbd } from "@/components/ui/kbd";
import { NativeSelect } from "@/components/ui/native-select";
import { Skeleton } from "@/components/ui/skeleton";
import { api, errorMessage, unwrap, type Schemas } from "@/lib/api/client";
import { useLevelHint } from "@/lib/audio/level-hint";
import { listMicrophones, MicCapture } from "@/lib/audio/mic-capture";
import { useT } from "@/i18n";
import { VoiceActivityDetector } from "@/lib/audio/vad";
import { textDir } from "@/lib/languages";
import { useFillViewport } from "@/lib/use-fill-viewport";
import { isTyping, useShortcuts } from "@/lib/use-shortcuts";
import { cn } from "@/lib/utils";
import { type ServerMessage, type SpeakerRole, type TurnSpeaker, TranslationSocket } from "@/lib/ws/translation-socket";

import { ConsentPanel } from "./consent-panel";
import { type LanguageCode, languageName } from "./languages";
import { type TurnView, TurnBubble } from "./turn-bubble";
import { useAudioQueue } from "./use-audio-queue";

type Session = Schemas["SessionOut"];

function useElapsed(running: boolean): number {
  const [seconds, setSeconds] = useState(0);
  useEffect(() => {
    if (!running) return;
    const started = Date.now();
    const t = setInterval(() => setSeconds(Math.floor((Date.now() - started) / 1000)), 250);
    return () => {
      clearInterval(t);
      setSeconds(0);
    };
  }, [running]);
  return seconds;
}

export function LiveSession({ sessionId }: { sessionId: string }) {
  const qc = useQueryClient();
  const sessionQuery = useQuery({
    queryKey: ["translation-session", sessionId],
    queryFn: () => unwrap(api.GET("/api/v1/translation/sessions/{session_id}", {
      params: { path: { session_id: sessionId } } })),
  });
  const history = useQuery({
    queryKey: ["translation-transcript", sessionId],
    queryFn: () => unwrap(api.GET("/api/v1/translation/sessions/{session_id}/transcript", {
      params: { path: { session_id: sessionId } } })),
  });

  const session = sessionQuery.data;
  if (sessionQuery.isPending || history.isPending) return <Skeleton className="h-96" />;
  if (sessionQuery.isError) return <ErrorState message={errorMessage(sessionQuery.error)} />;
  if (history.isError) return <ErrorState message={errorMessage(history.error)} />;
  if (!session) return null;

  if (session.consent_missing.length > 0 && session.status !== "ended") {
    return (
      <ConsentPanel
        patientLanguage={session.patient_language}
        submit={({ granted, language, witness }) =>
          unwrap(api.POST("/api/v1/translation/sessions/{session_id}/consent", {
            params: { path: { session_id: sessionId } },
            body: { granted, language_presented: language, method: "verbal_witnessed", witness_name: witness },
          }))}
        onRecorded={(s) => qc.setQueryData(["translation-session", sessionId], s as Session)}
      />
    );
  }
  return (
    <Conversation
      session={session}
      initialTurns={history.data.map((t) => ({
        key: t.transcript.id, speaker: t.transcript.speaker_role as SpeakerRole, status: "done" as const,
        transcript: t.transcript, translation: t.translation ?? undefined, audioUrl: t.audio_url,
      }))}
      onSessionChange={(s) => qc.setQueryData(["translation-session", sessionId], s)}
    />
  );
}

export function Conversation({
  session,
  initialTurns,
  onSessionChange,
  statusOverride,
  embedded = false,
  highlightIds = [],
}: {
  session: Session;
  initialTurns: TurnView[];
  onSessionChange: (s: Session) => void;
  /** Status owned by a parent (e.g. a consultation that pauses/stops its capture session). */
  statusOverride?: string;
  /** Inside the consultation workspace: languages and pause/stop are controlled by the consultation. */
  embedded?: boolean;
  /** Transcript ids to highlight (sources of a selected note item). */
  highlightIds?: string[];
}) {
  const t = useT("translator");
  const [turns, setTurns] = useState<TurnView[]>(initialTurns);
  const [connected, setConnected] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [active, setActive] = useState<TurnSpeaker | null>(null);
  const [handsFree, setHandsFree] = useState(false);
  // Live captions: offered by the server when speech recognition streams; turned off if the provider refuses
  const [liveCaptions, setLiveCaptions] = useState(false);
  const [info, setInfo] = useState<string | null>(null);
  const liveCaptionsRef = useRef(false);
  const [ownStatus, setStatus] = useState(session.status);
  const status = statusOverride ?? ownStatus;
  const [speak, setSpeak] = useState(true);
  const [level, setLevel] = useState(0);
  const [mics, setMics] = useState<MediaDeviceInfo[]>([]);
  const [micId, setMicId] = useState<string>("");
  const [typed, setTyped] = useState("");
  const [typedRole, setTypedRole] = useState<TurnSpeaker>("auto");
  const socket = useRef<TranslationSocket | null>(null);
  const mic = useRef<MicCapture | null>(null);
  const listRef = useRef<HTMLOListElement>(null);
  const { enqueue: playAudio, stop: stopAudio, error: audioError, playing } = useAudioQueue();
  // Hands-free (Phase 2 follow-up): the detector opens and closes turns; the server infers the speaker.
  const vad = useRef(new VoiceActivityDetector());
  const lastLevel = useRef(0);
  const playingRef = useRef<string | null>(null);
  const onFrameRef = useRef<(pcm: ArrayBuffer) => void>((pcm) => socket.current?.sendAudio(pcm));
  useEffect(() => {
    playingRef.current = playing;
  }, [playing]);
  const elapsed = useElapsed(active !== null);
  const speakRef = useRef(speak);
  useEffect(() => {
    speakRef.current = speak;
  }, [speak]);
  useEffect(() => {
    liveCaptionsRef.current = liveCaptions;
  }, [liveCaptions]);

  // Saved turns in the order they were spoken (a hands-free turn split by speaker adds its later pieces after
  // the fact); turns still being recorded or processed stay at the end, in arrival order.
  const ordered = useMemo(
    () => [...turns].sort((a, b) => (a.transcript?.sequence ?? Infinity) - (b.transcript?.sequence ?? Infinity)),
    [turns],
  );

  const upsert = useCallback((key: string, patch: Partial<TurnView> & { speaker?: TurnSpeaker }) => {
    setTurns((prev) => {
      const i = prev.findIndex((t) => t.key === key);
      if (i === -1) return [...prev, { key, speaker: patch.speaker ?? "doctor", status: "processing", ...patch }];
      const next = [...prev];
      next[i] = { ...next[i]!, ...patch };
      return next;
    });
  }, []);

  const onMessage = useCallback((msg: ServerMessage) => {
    switch (msg.type) {
      case "session.ready":
        setConnected(true);
        setLiveCaptions(!!msg.live_captions);
        break;
      case "transcript.partial":
        upsert(`ws-${msg.turn_id}`, { partial: msg.text, partialLanguage: msg.language });
        break;
      case "live.unavailable":
        setLiveCaptions(false);
        setInfo(msg.message);
        break;
      case "turn.started":
        upsert(`ws-${msg.turn_id}`, { speaker: msg.speaker_role, status: "recording" });
        break;
      case "turn.processing":
        upsert(`ws-${msg.turn_id}`, { status: "processing" });
        break;
      case "transcript.final":
        upsert(`ws-${msg.turn_id}`, { transcript: msg.transcript, speaker: msg.transcript.speaker_role as SpeakerRole });
        break;
      case "transcript.cleaned": // fillers and stumbles taken out after the turn; the heard line stays
        upsert(`ws-${msg.turn_id}`, { transcript: msg.transcript });
        break;
      case "translation.final":
        upsert(`ws-${msg.turn_id}`, { translation: msg.translation, status: "done", checking: !!msg.checking });
        break;
      case "translation.update":
        upsert(`ws-${msg.turn_id}`, { translation: msg.translation, checking: false });
        break;
      case "tts.ready":
        upsert(`ws-${msg.turn_id}`, { audioUrl: msg.audio_url });
        if (speakRef.current) playAudio(msg.audio_url);
        break;
      case "session.status":
        setStatus(msg.status);
        break;
      case "error":
        if (msg.turn_id !== null && msg.turn_id !== undefined) {
          upsert(`ws-${msg.turn_id}`, { status: "error", error: msg.message });
        } else {
          setNotice(msg.message);
        }
        break;
      default:
        break;
    }
  }, [upsert, playAudio]);

  // Connect (one-time ticket) and reconnect if the socket drops. Pausing keeps the connection.
  const sessionEnded = session.status === "ended";
  useEffect(() => {
    let cancelled = false;
    let retry: ReturnType<typeof setTimeout> | null = null;
    async function connect() {
      try {
        const ticket = await unwrap(api.POST("/api/v1/translation/sessions/{session_id}/ws-ticket", {
          params: { path: { session_id: session.id } } }));
        if (cancelled) return;
        const ws = new TranslationSocket({
          onMessage,
          onClose: (code) => {
            setConnected(false);
            if (!cancelled && code !== 1000) retry = setTimeout(() => void connect(), 2000);
          },
        });
        await ws.connect(ticket.url);
        socket.current = ws;
        setNotice(null);
      } catch (err) {
        setNotice(errorMessage(err) || "Could not connect to the translation service. Retrying…");
        if (!cancelled) retry = setTimeout(() => void connect(), 3000);
      }
    }
    if (!sessionEnded) void connect();
    return () => {
      cancelled = true;
      if (retry) clearTimeout(retry);
      socket.current?.close();
      socket.current = null;
    };
  }, [session.id, sessionEnded, onMessage]);

  // Microphone lifecycle (recreated when the device changes).
  useEffect(() => {
    const capture = new MicCapture({
      deviceId: micId || undefined,
      onFrame: (pcm) => onFrameRef.current(pcm),
      onLevel: (l) => {
        lastLevel.current = l;
        setLevel(l);
      },
    });
    mic.current = capture;
    return () => {
      void capture.close();
      mic.current = null;
    };
  }, [micId]);

  // The conversation fills the screen and only the turn list scrolls. It follows the newest turn, unless the
  // doctor has scrolled up to read: then it stays put and offers "↓ N new" (or the End key) to jump back.
  const [rootEl, setRootEl] = useState<HTMLDivElement | null>(null);
  const scrollRef = useRef<HTMLElement>(null);
  const height = useFillViewport(rootEl);
  const [following, setFollowing] = useState(true);
  const [seenCount, setSeenCount] = useState(0); // turns on screen when the doctor scrolled up
  const followingRef = useRef(true);
  const turnCount = useRef(0);
  useEffect(() => {
    turnCount.current = turns.length;
  }, [turns.length]);
  const toLatest = useCallback((smooth = true) => {
    const el = scrollRef.current;
    if (!el) return;
    el.scrollTo({ top: el.scrollHeight, behavior: smooth ? "smooth" : "auto" });
    followingRef.current = true;
    setFollowing(true);
  }, []);
  const lastTop = useRef(0);
  const onListScroll = useCallback(() => {
    const el = scrollRef.current;
    if (!el) return;
    const scrolledUp = el.scrollTop < lastTop.current - 4; // only the doctor scrolling up stops following
    lastTop.current = el.scrollTop;
    const atBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 48;
    if (atBottom && !followingRef.current) {
      followingRef.current = true;
      setFollowing(true);
    } else if (scrolledUp && !atBottom && followingRef.current) {
      followingRef.current = false;
      setFollowing(false);
      setSeenCount(turnCount.current);
    }
  }, []);
  useEffect(() => {
    if (followingRef.current) {
      const el = scrollRef.current;
      if (el) el.scrollTop = el.scrollHeight; // new turn or a growing live caption: keep the latest in view
    }
  }, [turns, height]);
  const unseen = following ? 0 : Math.max(0, turns.length - seenCount);
  // A note item's sources: bring the first highlighted turn into view
  useEffect(() => {
    if (!highlightIds.length) return;
    scrollRef.current?.querySelector("[data-highlighted]")?.scrollIntoView({ block: "center", behavior: "smooth" });
  }, [highlightIds]);

  const startTurn = useCallback(async (role: SpeakerRole) => {
    if (!socket.current?.open || !mic.current) return;
    try {
      await mic.current.open();
      if (mics.length === 0) setMics(await listMicrophones());
      stopAudio(); // never record over our own playback
      socket.current.send({ type: "turn.start", speaker_role: role, stream: liveCaptionsRef.current });
      await mic.current.start();
      setActive(role);
    } catch {
      setNotice("Microphone access was blocked. Allow the microphone in the browser and try again.");
    }
  }, [stopAudio, mics.length]);

  const endTurn = useCallback(() => {
    mic.current?.stop();
    socket.current?.send({ type: "turn.end" });
    setActive(null);
  }, []);

  // Hands-free tells speakers apart by language: the patient's is auto-detected, or set and different from the doctor's
  // Same language on both sides: recorded for the clinical note, nothing translated or read aloud
  const recordOnly = session.mode === "transcribe";
  const handsFreeAvailable =
    session.auto_detect || (!!session.patient_language && session.patient_language !== session.doctor_language);
  const live = connected && status !== "ended" && status !== "paused";
  const handsFreeOn = handsFree && handsFreeAvailable && live;
  // Typed messages default to "by language" too; without a way to tell speakers apart, fall back to the doctor
  const typedSpeaker: TurnSpeaker = typedRole === "auto" && !handsFreeAvailable ? "doctor" : typedRole;

  const toggle = useCallback((role: SpeakerRole) => {
    if (handsFreeOn) return; // the buttons are replaced by the detector while hands-free is on
    if (active === role) endTurn();
    else if (active === null) void startTurn(role);
  }, [active, endTurn, startTurn, handsFreeOn]);


  // Hands-free: the microphone stays open; only detected speech is sent, as "auto" turns. While translated
  // speech is playing the detector is held, so the app never records its own voice.
  useEffect(() => {
    if (!handsFreeOn) return;
    const detector = vad.current;
    detector.reset();
    onFrameRef.current = (pcm) => {
      const ws = socket.current;
      if (!ws?.open) return;
      if (playingRef.current && !detector.speaking) {
        detector.reset();
        return;
      }
      for (const ev of detector.push(pcm, lastLevel.current)) {
        if (ev.type === "speech.start") {
          ws.send({ type: "turn.start", speaker_role: "auto", stream: liveCaptionsRef.current });
          ev.preRoll.forEach((frame) => ws.sendAudio(frame));
          setActive("auto");
        } else if (ev.type === "frame") {
          ws.sendAudio(ev.pcm);
        } else {
          ws.send({ type: "turn.end" });
          setActive(null);
        }
      }
    };
    let stopped = false;
    void (async () => {
      try {
        await mic.current?.start();
        if (mics.length === 0 && !stopped) setMics(await listMicrophones());
      } catch {
        setNotice("Microphone access was blocked. Allow the microphone in the browser and try again.");
        setHandsFree(false);
      }
    })();
    return () => {
      stopped = true;
      if (detector.speaking) socket.current?.send({ type: "turn.end" });
      detector.reset();
      mic.current?.stop();
      setActive(null);
      onFrameRef.current = (pcm) => socket.current?.sendAudio(pcm);
    };
    // micId: a new microphone recreates the capture, so restart on it too
  }, [handsFreeOn, micId, mics.length]);

  // Leaving the conditions (languages changed, paused, ended, disconnected) switches hands-free off.

  async function updateLanguages(body: Schemas["SessionUpdate"]) {
    try {
      const s = await unwrap(api.PATCH("/api/v1/translation/sessions/{session_id}", {
        params: { path: { session_id: session.id } }, body }));
      onSessionChange(s);
    } catch (err) {
      setNotice(errorMessage(err));
    }
  }

  async function setSessionStatus(action: "pause" | "resume" | "end") {
    if (active) endTurn();
    const path = `/api/v1/translation/sessions/{session_id}/${action}` as "/api/v1/translation/sessions/{session_id}/pause";
    try {
      const s = await unwrap(api.POST(path, { params: { path: { session_id: session.id } } }));
      setStatus(s.status);
      onSessionChange(s);
    } catch (err) {
      setNotice(errorMessage(err));
    }
  }

  const ended = status === "ended";
  const paused = status === "paused";
  const canSpeak = connected && !ended && !paused;

  // Keyboard: the doctor runs the conversation without the mouse (shown on the buttons; ? lists them).
  // In a consultation the page owns pause and finish (K, Shift+E). Consent stays a deliberate click.
  const [showKeys, setShowKeys] = useState(false);
  const [confirmEnd, setConfirmEnd] = useState(false);
  const [patientView, setPatientView] = useState(false);
  useShortcuts({
    End: () => toLatest(),
    ...(recordOnly ? {} : { f: () => setPatientView((v) => !v) }),
    // Arrows follow the layout: doctor on the left, patient on the right
    ArrowLeft: () => toggle("doctor"),
    ArrowRight: () => toggle("patient"),
    l: () => {
      if (handsFreeAvailable && canSpeak) setHandsFree(!handsFreeOn);
    },
    ...(recordOnly ? {} : { m: () => setSpeak((v) => !v) }),
    s: () => stopAudio(),
    r: () => {
      const last = [...ordered].reverse().find((x) => x.audioUrl);
      if (last?.audioUrl) playAudio(last.audioUrl);
    },
    t: () => document.getElementById("typed-text")?.focus(),
    "?": () => setShowKeys((v) => !v),
    ...(!embedded && !ended
      ? {
          k: () => void setSessionStatus(paused ? "resume" : "pause"),
          "shift+e": () => setConfirmEnd(true),
        }
      : {}),
    ...(confirmEnd
      ? {
          Enter: () => {
            setConfirmEnd(false);
            void setSessionStatus("end");
          },
        }
      : {}),
    Escape: (e) => {
      if (isTyping(e.target)) (e.target as HTMLElement).blur();
      else if (patientView) setPatientView(false);
      else if (confirmEnd) setConfirmEnd(false);
      else if (showKeys) setShowKeys(false);
      else return false; // nothing here: let the consultation page close its own prompt
    },
  });

  return (
    <div ref={setRootEl} className="flex min-h-[26rem] min-w-0 flex-col gap-3" style={height ? { height } : undefined}>
      {patientView ? (
        <PatientView turns={ordered} patientLanguage={session.patient_language} recording={active !== null}
          onClose={() => setPatientView(false)} onReplay={playAudio} />
      ) : null}
      {/* Controls (stay at the top) */}
      <Card size="sm" className="shrink-0">
        <CardContent className="flex flex-wrap items-end gap-3">
          {mics.length > 1 ? (
            <label className="grid gap-1 text-xs font-medium">
              Microphone
              <NativeSelect value={micId} onChange={(e) => setMicId(e.target.value)} disabled={active !== null}>
                <option value="">System default</option>
                {mics.map((m) => <option key={m.deviceId} value={m.deviceId}>{m.label || "Microphone"}</option>)}
              </NativeSelect>
            </label>
          ) : null}
          {recordOnly ? (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-patient/30 bg-patient-soft px-2.5 py-1 text-xs font-semibold text-patient-ink"
              data-testid="record-only" title="Doctor and patient share a language: the conversation is recorded for the clinical note">
              <Mic className="size-3.5" aria-hidden="true" /> Record only · no translation
            </span>
          ) : null}
          <div className="ml-auto flex flex-wrap items-center gap-2">
            <RecordingIndicator active={active !== null} paused={paused} elapsed={elapsed} level={level} />
            {handsFreeAvailable && !ended ? (
              <Button variant={handsFreeOn ? "default" : "outline"} size="sm" aria-pressed={handsFreeOn}
                disabled={!canSpeak} onClick={() => setHandsFree(!handsFreeOn)} title={t("liveHint")}
                aria-keyshortcuts="L">
                <Ear aria-hidden="true" /> {handsFreeOn ? t("handsFreeOn") : t("handsFree")}<Kbd>L</Kbd>
              </Button>
            ) : null}
            {recordOnly ? null : (
              <Button variant="outline" size="sm" onClick={() => setSpeak((v) => !v)} aria-pressed={speak}
                aria-keyshortcuts="M">
                {speak ? <Volume2 aria-hidden="true" /> : <VolumeX aria-hidden="true" />}
                {speak ? t("speakingAloud") : t("muted")}<Kbd>M</Kbd>
              </Button>
            )}
            {!ended && !embedded ? (
              <>
                <Button variant="outline" size="sm" onClick={() => void setSessionStatus(paused ? "resume" : "pause")}
                  aria-keyshortcuts="K">
                  {paused ? <Play aria-hidden="true" /> : <Pause aria-hidden="true" />} {paused ? t("resume") : t("pause")}
                  <Kbd>K</Kbd>
                </Button>
                <Button variant="outline" size="sm" onClick={() => setConfirmEnd(true)} aria-keyshortcuts="Shift+E">
                  <Square aria-hidden="true" /> {t("end")}<Kbd>⇧E</Kbd>
                </Button>
              </>
            ) : null}
            {recordOnly ? null : (
              <Button variant="outline" size="sm" onClick={() => setPatientView(true)} aria-keyshortcuts="F"
                title="Large text of the doctor's latest words, in the patient's language, to show the patient">
                <Presentation aria-hidden="true" /> Patient view<Kbd>F</Kbd>
              </Button>
            )}
            <Button variant="ghost" size="sm" onClick={() => setShowKeys((v) => !v)} aria-pressed={showKeys}
              aria-keyshortcuts="?" aria-label="Keyboard shortcuts">
              <Keyboard aria-hidden="true" /><Kbd>?</Kbd>
            </Button>
          </div>
        </CardContent>
      </Card>

      <div className="grid shrink-0 gap-3 empty:hidden">
      {notice ? <Alert variant="destructive"><AlertDescription>{notice}</AlertDescription></Alert> : null}
      {audioError ? <Alert><AlertDescription>{audioError}</AlertDescription></Alert> : null}
      {info ? <Alert><AlertDescription>{info}</AlertDescription></Alert> : null}
      {confirmEnd ? (
        <Alert role="alertdialog" aria-label="End the conversation?">
          <AlertDescription className="flex flex-wrap items-center gap-2">
            End this conversation? It cannot be continued afterwards.
            <Button size="sm" variant="destructive" autoFocus
              onClick={() => { setConfirmEnd(false); void setSessionStatus("end"); }}>
              End<Kbd className="border-destructive-foreground/40 bg-transparent text-inherit">Enter</Kbd>
            </Button>
            <Button size="sm" variant="outline" onClick={() => setConfirmEnd(false)}>
              Keep going<Kbd>Esc</Kbd>
            </Button>
          </AlertDescription>
        </Alert>
      ) : null}
      {showKeys ? <ShortcutList embedded={embedded} recordOnly={recordOnly} /> : null}
      </div>

      {/* Conversation: the only part that scrolls */}
      <div className="relative min-h-0 flex-1">
        <section ref={scrollRef} onScroll={onListScroll} aria-label="Conversation" aria-live="polite"
          tabIndex={0} className="h-full overflow-y-auto rounded-xl border bg-muted/50 p-2 focus-visible:outline-2">
          {turns.length === 0 ? (
            <p className="py-16 text-center text-sm text-muted-foreground">
              {session.auto_detect
                ? "Let the patient speak first so their language can be detected."
                : "Press a speaker button and start talking."}
            </p>
          ) : (
            <ol ref={listRef} className="grid gap-1.5">
              {ordered.map((t) => (
                <TurnBubble key={t.key} turn={t} onReplay={playAudio}
                  highlighted={!!t.transcript && highlightIds.includes(t.transcript.id)}
                  onCorrected={(translation) => setTurns((prev) => prev.map((x) =>
                    x.translation?.id === translation.id ? { ...x, translation } : x))} />
              ))}
            </ol>
          )}
        </section>
        {!following && turns.length > 0 ? (
          <Button size="sm" className="absolute bottom-3 left-1/2 -translate-x-1/2 shadow-md" onClick={() => toLatest()}
            aria-keyshortcuts="End">
            <ArrowDown aria-hidden="true" /> {unseen > 0 ? `${unseen} new` : "Latest"}
            <Kbd className="border-primary-foreground/40 bg-transparent text-inherit">End</Kbd>
          </Button>
        ) : null}
      </div>

      {ended && embedded ? null : ended ? (
        <p className="shrink-0 text-center text-sm text-muted-foreground">
          This session has ended. <Link href="/translator" className="text-primary hover:underline">Start a new one</Link>
        </p>
      ) : (
        <div className="grid shrink-0 gap-2">
          {/* Live (hands-free) status */}
          {handsFreeOn ? (
            <div role="status" className="flex items-center justify-center gap-2 rounded-lg border border-recording/40 bg-recording/5 px-3 py-1.5 text-sm font-medium">
              <Mic className="size-4 text-recording" aria-hidden="true" />
              {active ? t("hearing") : playing ? t("playingHeld") : t("listening")}
              <span className="font-normal text-muted-foreground">
                · {t("speakerFromLanguage", { doctor: session.doctor_language, patient: session.patient_language ?? t("autoDetect") })}
              </span>
            </div>
          ) : null}
          {/* The two sides: doctor on the left (←), patient on the right (→) */}
          <div className="relative grid gap-3 sm:grid-cols-2">
            <SpeakerCard role="doctor" active={active} disabled={!canSpeak} onToggle={toggle} shortcut="←"
              ariaKey="ArrowLeft" language={languageName(session.doctor_language)} level={level} elapsed={elapsed}
              handsFree={handsFreeOn}
              languageControl={embedded ? undefined : (
                <NativeSelect aria-label="Doctor speaks" value={session.doctor_language} disabled={ended || active !== null}
                  className="h-7 w-full max-w-44 bg-card text-xs"
                  onChange={(e) => void updateLanguages({ doctor_language: e.target.value as LanguageCode })}>
                  <LanguageOptions native={false} />
                </NativeSelect>
              )} />
            <SpeakerCard role="patient" active={active} disabled={!canSpeak} onToggle={toggle} shortcut="→"
              ariaKey="ArrowRight" level={level} elapsed={elapsed} handsFree={handsFreeOn}
              language={session.auto_detect || !session.patient_language ? "Auto-detect" : languageName(session.patient_language)}
              languageControl={embedded ? undefined : (
                <NativeSelect aria-label="Patient speaks" value={session.auto_detect ? "auto" : (session.patient_language ?? "auto")}
                  disabled={ended || active !== null} className="h-7 w-full max-w-44 bg-card text-xs"
                  onChange={(e) => void updateLanguages(
                    e.target.value === "auto" ? { auto_detect: true } : { patient_language: e.target.value as LanguageCode })}>
                  <option value="auto">Auto-detect</option>
                  <LanguageOptions />
                </NativeSelect>
              )} />
            {!embedded && !session.auto_detect && session.patient_language ? (
              <Button variant="outline" size="icon-sm" aria-label="Swap languages" title="Swap the doctor's and patient's languages"
                disabled={ended || active !== null}
                className="absolute top-1/2 left-1/2 hidden -translate-x-1/2 -translate-y-1/2 rounded-full bg-card shadow-card sm:inline-flex"
                onClick={() => void updateLanguages({
                  doctor_language: session.patient_language as LanguageCode,
                  patient_language: session.doctor_language as LanguageCode,
                })}>
                <ArrowLeftRight aria-hidden="true" />
              </Button>
            ) : null}
          </div>
          {/* Typed fallback */}
          <form className="flex gap-2" onSubmit={(e) => {
            e.preventDefault();
            if (!typed.trim() || !socket.current?.open) return;
            socket.current.send({ type: "text", speaker_role: typedSpeaker, text: typed.trim() });
            setTyped("");
          }}>
            <label htmlFor="typed-role" className="sr-only">Typed message from</label>
            <NativeSelect id="typed-role" className="w-32 sm:w-48" value={typedSpeaker}
              onChange={(e) => setTypedRole(e.target.value as TurnSpeaker)}>
              {handsFreeAvailable ? <option value="auto">{t("byLanguage")}</option> : null}
              <option value="doctor">Doctor</option>
              <option value="patient">Patient</option>
            </NativeSelect>
            <label htmlFor="typed-text" className="sr-only">Type a message to translate</label>
            <Input id="typed-text" value={typed} onChange={(e) => setTyped(e.target.value)} maxLength={2000}
              placeholder={t("typePlaceholder")} disabled={!canSpeak} />
            <Button type="submit" variant="secondary" disabled={!canSpeak || !typed.trim()}>
              <Send aria-hidden="true" /> {recordOnly ? "Add" : t("translate")}
            </Button>
          </form>
        </div>
      )}
    </div>
  );
}

const SHORTCUTS: [keys: string[], action: string][] = [
  [["←"], "Doctor speaking: start, then stop & translate"],
  [["→"], "Patient speaking: start, then stop & translate"],
  [["L"], "Live on/off: listens continuously, speaker from the language"],
  [["M"], "Read translations aloud on/off"],
  [["S"], "Stop the voice that is playing"],
  [["R"], "Replay the last translation"],
  [["T"], "Type a message (Enter sends, Esc leaves the box)"],
  [["F"], "Patient view: the doctor's latest words in large text, to show the patient"],
  [["End"], "Jump to the latest turn"],
];

/** The conversation's keyboard shortcuts (toggled with ?). In a consultation the page adds pause and finish. */
function ShortcutList({ embedded, recordOnly = false }: { embedded: boolean; recordOnly?: boolean }) {
  const translationOnly = new Set(["L", "M", "S", "R", "F"]);
  const rows: [string[], string][] = [
    ...SHORTCUTS.filter(([keys]) => !recordOnly || !translationOnly.has(keys[0] ?? "")),
    [["K"], embedded ? "Pause / resume the consultation" : "Pause / resume"],
    [["⇧", "E"], embedded ? "Finish & draft records (then Enter to confirm)" : "End the conversation (then Enter to confirm)"],
    [["?"], "Show or hide this list"],
  ];
  return (
    <Card size="sm">
      <CardContent>
        <p className="mb-2 text-sm font-medium">Keyboard shortcuts</p>
        <dl className="grid gap-x-6 gap-y-1.5 text-sm sm:grid-cols-2">
          {rows.map(([keys, action]) => (
            <div key={action} className="flex items-center gap-2">
              <dt className="flex min-w-12 shrink-0">{keys.map((k) => <Kbd key={k} aria-hidden={false} className="ml-0 mr-1">{k}</Kbd>)}</dt>
              <dd className="text-muted-foreground">{action}</dd>
            </div>
          ))}
        </dl>
        <p className="mt-2 text-xs text-muted-foreground">
          Keys do nothing while you type in a box. The patient&apos;s consent is always recorded with a click.
        </p>
      </CardContent>
    </Card>
  );
}

/** A row of bars that follows the microphone level while this side is speaking (still when it is not). */
function Waveform({ level, live, role }: { level: number; live: boolean; role: SpeakerRole }) {
  const shape = [0.35, 0.6, 0.9, 0.55, 1, 0.7, 0.4];
  return (
    <span className="hidden h-8 items-center gap-[3px] sm:flex" aria-hidden="true">
      {shape.map((s, i) => (
        <span key={i}
          className={cn("w-[3px] rounded-full transition-[height] duration-100",
            live ? "bg-recording" : role === "doctor" ? "bg-doctor/35" : "bg-patient/35")}
          style={{ height: `${Math.max(18, Math.round((live ? Math.min(1, level * 2.2) : 0.35) * s * 100))}%` }} />
      ))}
    </span>
  );
}

/**
 * One side of the conversation: who, their language, a level wave, a status, and the microphone. Doctor on the
 * left (blue, ←), patient on the right (teal, →). The microphone keeps the spoken label "Doctor speaking (←)" /
 * "Stop & translate (←)" for screen readers and tests.
 */
function SpeakerCard({ role, active, disabled, onToggle, shortcut, ariaKey, language, languageControl, level, elapsed,
  handsFree }: {
  role: SpeakerRole; active: TurnSpeaker | null; disabled: boolean; onToggle: (r: SpeakerRole) => void;
  /** Shown in the label, e.g. "←". */
  shortcut: string;
  /** The key's name for assistive technology, e.g. "ArrowLeft". */
  ariaKey: string;
  language: string;
  /** A language menu (translator) instead of the plain language name (consultation). */
  languageControl?: ReactNode;
  level: number;
  elapsed: number;
  handsFree: boolean;
}) {
  const t = useT("translator");
  const recording = active === role;
  const doctor = role === "doctor";
  const Icon = doctor ? Stethoscope : UserRound;
  const hint = useLevelHint(level, recording);
  const status = recording
    ? `Listening ${String(Math.floor(elapsed / 60)).padStart(2, "0")}:${String(elapsed % 60).padStart(2, "0")}`
    : handsFree ? "Live: speaker from language" : disabled ? "Not available" : `Ready · press ${shortcut}`;
  return (
    <div className={cn(
      "flex min-w-0 items-center gap-3 rounded-xl border p-3 transition-colors",
      doctor ? "border-doctor/20 bg-doctor-soft" : "border-patient/25 bg-patient-soft",
      recording && "border-recording/50 ring-2 ring-recording/60",
    )} data-testid={`speaker-${role}`}>
      <span className={cn("grid size-10 shrink-0 place-items-center rounded-[10px] bg-card shadow-card",
        doctor ? "text-doctor" : "text-patient")}>
        <Icon className="size-5" aria-hidden="true" />
      </span>
      <div className="min-w-0 flex-1">
        <p className={cn("text-sm font-semibold", doctor ? "text-doctor-ink" : "text-patient-ink")}>
          {doctor ? "Doctor" : "Patient"}
          {languageControl ? null : <span className="font-normal text-muted-foreground"> · {language}</span>}
        </p>
        {languageControl ? <div className="mt-1">{languageControl}</div> : (
          <p className={cn("truncate text-xs", recording ? "font-medium text-recording" : "text-muted-foreground")}
            role={recording ? "status" : undefined}>
            {status}
          </p>
        )}
      </div>
      {languageControl ? (
        <p className={cn("hidden max-w-32 truncate text-xs lg:block", recording ? "font-medium text-recording" : "text-muted-foreground")}
          role={recording ? "status" : undefined}>
          {status}
        </p>
      ) : null}
      {hint ? (
        <p className="max-w-36 text-xs font-medium leading-tight text-warning-ink" role="status" data-testid="level-hint">
          {hint === "quiet" ? "Too quiet: move closer to the microphone" : "Too loud: move back a little"}
        </p>
      ) : null}
      <Waveform level={level} live={recording} role={role} />
      <Button
        size="icon-lg"
        className={cn("size-12 shrink-0 rounded-full shadow-md transition-transform hover:scale-105 active:scale-95",
          recording ? "bg-recording text-white hover:bg-recording/90"
            : doctor ? "bg-doctor text-white hover:bg-doctor/90" : "bg-patient text-white hover:bg-patient/90")}
        disabled={disabled || handsFree || (active !== null && !recording)}
        aria-pressed={recording}
        aria-keyshortcuts={ariaKey}
        aria-label={recording ? t("stopAndTranslate", { shortcut }) : t(doctor ? "doctorSpeaking" : "patientSpeaking", { shortcut })}
        title={recording ? t("stopAndTranslate", { shortcut }) : t(doctor ? "doctorSpeaking" : "patientSpeaking", { shortcut })}
        onClick={() => onToggle(role)}
      >
        {recording ? <MicOff className="size-5" aria-hidden="true" /> : <Mic className="size-5" aria-hidden="true" />}
      </Button>
    </div>
  );
}

function RecordingIndicator({ active, paused, elapsed, level }: {
  active: boolean; paused: boolean; elapsed: number; level: number;
}) {
  const t = useT("translator");
  if (paused) {
    return <span role="status" className="rounded-md bg-warning/20 px-2 py-1 text-xs font-semibold">{t("paused")}</span>;
  }
  if (!active) return null;
  const mm = String(Math.floor(elapsed / 60)).padStart(2, "0");
  const ss = String(elapsed % 60).padStart(2, "0");
  return (
    <span role="status" aria-live="assertive"
      className="inline-flex items-center gap-2 rounded-md bg-recording/10 px-2 py-1 text-xs font-semibold text-recording">
      <span className="size-2.5 rounded-full bg-recording" aria-hidden="true" />
      {t("rec", { time: `${mm}:${ss}` })}
      <span className="h-2 w-12 overflow-hidden rounded bg-recording/20" aria-hidden="true">
        <span className="block h-full bg-recording" style={{ width: `${Math.min(100, level * 140)}%` }} />
      </span>
    </span>
  );
}

/**
 * Patient view: the doctor's latest words in the patient's language, in large text, for turning the screen to
 * the patient. Follows the conversation live; the doctor keeps using the keys (arrows, R, F or Esc to close).
 */
function PatientView({ turns, patientLanguage, recording, onClose, onReplay }: {
  turns: TurnView[];
  patientLanguage: string | null;
  recording: boolean;
  onClose: () => void;
  onReplay: (url: string) => void;
}) {
  const latest = [...turns].reverse().find((x) => x.speaker === "doctor" && x.translation);
  const tr = latest?.translation;
  const text = tr ? (tr.corrected_text ?? tr.translated_text) : null;
  const language = tr?.target_language ?? patientLanguage ?? undefined;
  const pending = turns.at(-1);
  const waiting = pending && pending.speaker !== "patient" && pending.status !== "done" && pending.status !== "error";
  return (
    <div role="dialog" aria-modal="true" aria-label="Patient view"
      className="fixed inset-0 z-50 flex flex-col bg-background p-6 sm:p-10" data-testid="patient-view">
      <div className="flex items-center justify-between gap-3 text-sm text-muted-foreground">
        <span>{recording ? "Listening…" : waiting ? "Translating…" : "The doctor says"}</span>
        <Button variant="outline" size="sm" onClick={onClose} aria-keyshortcuts="F Escape">
          <X aria-hidden="true" /> Close<Kbd>F</Kbd>
        </Button>
      </div>
      <div className="flex flex-1 items-center justify-center overflow-y-auto">
        {text ? (
          <p lang={language} dir={language ? textDir(language) : undefined} data-testid="patient-view-text"
            className={cn("max-w-5xl text-center font-semibold leading-snug",
              text.length > 160 ? "text-3xl sm:text-4xl" : "text-4xl sm:text-6xl")}>
            {text}
          </p>
        ) : (
          <p className="text-center text-2xl text-muted-foreground">Waiting for the doctor to speak…</p>
        )}
      </div>
      {tr && latest?.audioUrl ? (
        <div className="flex justify-center">
          <Button size="lg" variant="secondary" onClick={() => onReplay(latest.audioUrl!)} aria-keyshortcuts="R">
            <Volume2 aria-hidden="true" /> Play again<Kbd>R</Kbd>
          </Button>
        </div>
      ) : null}
    </div>
  );
}
