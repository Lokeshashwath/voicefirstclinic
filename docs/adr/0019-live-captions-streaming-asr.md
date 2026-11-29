# ADR-0019: Live voice translation streams speech recognition per turn

- **Status:** Accepted (engineering); clinician review requested
- **Date:** 2026-11-29
- **Deciders:** Engineering (Phase 2 follow-up); owner and a clinician to review

## Context
Voice translation ran turn by turn: the browser sent a whole utterance, and the server transcribed it with one
REST call when the turn ended. Nothing appeared while someone spoke, and recognition only started after they
stopped. Hands-free mode (ADR-0018) already opens and closes turns automatically. What was missing for a live
conversation was text while speaking, and a shorter wait after the speaker pauses.

Sarvam offers a realtime speech-to-text WebSocket (`/speech-to-text-realtime/ws`, `saaras:v4`, beta, the
account must be enabled). It returns partial transcripts, one final per utterance, and with
`language_code=auto` the detected language and a confidence. A live check on 2026-11-29 confirmed the
project's key is enabled.

## Decision
- **Stream per turn, not per session.** The browser's voice activity detector (or a speaker button) still
  decides where a turn starts and ends. Each turn opens its own realtime session, sends audio in 100 ms chunks
  as it arrives, and sends `end` when the turn ends. Silence between turns is never sent, so it is never
  billed, and no session has to be kept alive.
- **One interface, behind the AI layer.** `ASRProvider.stream()` yields partial events, then exactly one final
  event with the whole turn's text, the detected language and confidence, the billed usage and the provider
  metadata. Application code calls `ai.stream()` (usage metered like `ai.call()`); only the Sarvam adapter
  speaks the vendor protocol. The mock streams too, for tests and local development.
- **The final transcript goes through the unchanged pipeline.** A streamed turn reaches `process_turn` as text
  plus its detected language. It skips the second recognition call, but language checks, speaker attribution
  (ADR-0018), drug-name masking, translation, back-translation checks, TTS, storage and audit are the same.
- **Never lose a turn.** The server keeps buffering the audio while streaming. If the stream fails (account not
  enabled, network, timeout), the same audio is recognised the normal way. When the failure will repeat
  (`unsupported`, `auth`), the client is told once (`live.unavailable`) and stops asking for captions.
- **Captions are labelled as provisional.** While Sarvam settles on the language, early partials can be in the
  wrong language for a fraction of a second. Partials are shown muted, marked "live caption, may change", and
  replaced by the final transcript. Only the final transcript is translated or stored.

## Alternatives considered
- **One realtime session for the whole conversation, with Sarvam's own endpointing.** Bills all silence, needs
  keepalives, and moves turn detection away from the app's detector, which also holds capture while the app
  plays a translation (so it never transcribes itself).
- **Repeated REST calls on the audio so far.** Re-bills the same audio several times per turn.
- **Translating partial text.** Partial text changes; translating it would show and speak unstable clinical
  content. Only the final text is translated.

## Consequences
- Text appears within about a second of speech starting. After the speaker pauses, the final transcript is
  usually ready sooner than with the REST call, because recognition ran while they spoke.
- The realtime API is beta. If Sarvam withdraws it, the app falls back to turn-by-turn recognition with no
  change in behaviour other than the missing captions.
- Verified on synthetic speech (Sarvam TTS) only: an 8 s Kannada sentence was transcribed identically by the
  REST and realtime paths. A check in a real clinic room is still needed (see GO_LIVE_CHECKLIST.md).
