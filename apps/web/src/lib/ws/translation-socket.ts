/** Typed client for the live translation WebSocket (protocol: API_DOCUMENTATION.md). */
import type { Schemas } from "@/lib/api/client";

export type Transcript = Schemas["TranscriptOut"];
export type Translation = Schemas["TranslationOut"];
export type SpeakerRole = "doctor" | "patient";
/** Hands-free: the server infers the speaker from the detected language. */
export type TurnSpeaker = SpeakerRole | "auto";

export type ServerMessage =
  | {
      type: "session.ready";
      session_id: string;
      status: string;
      doctor_language: string;
      patient_language: string | null;
      auto_detect: boolean;
      consent_missing: string[];
      is_mock: boolean;
      /** Streaming speech recognition is offered: text appears while the person speaks. */
      live_captions?: boolean;
    }
  | { type: "turn.started"; turn_id: number; speaker_role: TurnSpeaker; streaming?: boolean }
  | { type: "transcript.partial"; turn_id: number; text: string; language: string | null }
  | { type: "live.unavailable"; message: string }
  | { type: "turn.processing"; turn_id: number }
  | { type: "transcript.final"; turn_id: number; transcript: Transcript }
  /** The same transcript with ``clean_text`` (fillers and stumbles out, checked by the server); ``text`` as heard. */
  | { type: "transcript.cleaned"; turn_id: number; transcript: Transcript }
  /** The translation as soon as it exists; `checking`: the meaning check (back-translation) is still running. */
  | { type: "translation.final"; turn_id: number; translation: Translation; latency_ms: Record<string, number>; checking?: boolean }
  /** The meaning check finished: the same translation with its confidence and warnings. */
  | { type: "translation.update"; turn_id: number; translation: Translation }
  | { type: "tts.ready"; turn_id: number; translation_id: string; audio_url: string; speaker_role: SpeakerRole }
  | { type: "session.status"; status: string }
  | { type: "error"; code: string; message: string; retryable: boolean; turn_id: number | null }
  | { type: "pong" };

export type ClientMessage =
  | { type: "turn.start"; speaker_role: TurnSpeaker; language?: string | null; stream?: boolean }
  | { type: "turn.end" }
  | { type: "turn.cancel" }
  | { type: "text"; speaker_role: TurnSpeaker; text: string }
  | { type: "session.pause" }
  | { type: "session.resume" }
  | { type: "ping" };

/** Same origin by default (Nginx proxies /api/v1/ws/); NEXT_PUBLIC_WS_ORIGIN overrides in local dev. */
export function wsUrl(path: string): string {
  const configured = process.env.NEXT_PUBLIC_WS_ORIGIN;
  if (configured) return `${configured.replace(/\/$/, "")}${path}`;
  const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
  return `${proto}//${window.location.host}${path}`;
}

export class TranslationSocket {
  private ws: WebSocket | null = null;
  private pingTimer: ReturnType<typeof setInterval> | null = null;

  constructor(
    private readonly handlers: {
      onMessage: (msg: ServerMessage) => void;
      onClose: (code: number) => void;
    },
  ) {}

  connect(url: string): Promise<void> {
    return new Promise((resolve, reject) => {
      const ws = new WebSocket(wsUrl(url));
      ws.binaryType = "arraybuffer";
      ws.onopen = () => {
        this.pingTimer = setInterval(() => this.send({ type: "ping" }), 20_000);
        resolve();
      };
      ws.onerror = () => reject(new Error("Could not connect to the translation service."));
      ws.onmessage = (event: MessageEvent<string>) => {
        try {
          this.handlers.onMessage(JSON.parse(event.data) as ServerMessage);
        } catch {
          // ignore malformed frames
        }
      };
      ws.onclose = (event) => {
        if (this.pingTimer) clearInterval(this.pingTimer);
        this.handlers.onClose(event.code);
      };
      this.ws = ws;
    });
  }

  get open(): boolean {
    return this.ws?.readyState === WebSocket.OPEN;
  }

  send(message: ClientMessage): void {
    if (this.open) this.ws?.send(JSON.stringify(message));
  }

  sendAudio(pcm: ArrayBuffer): void {
    if (this.open) this.ws?.send(pcm);
  }

  close(): void {
    if (this.pingTimer) clearInterval(this.pingTimer);
    this.ws?.close(1000);
    this.ws = null;
  }
}
