# Phase 2: Standalone Voice Translator (MVP Priority 1)

**Release:** `v0.2.0` · **Prerequisite:** Phase 1 · **Next:** [Phase 3: Medical Scribe](PHASE_3_MEDICAL_SCRIBE.md)

## Goal

**Workflow A:** a Kannada-speaking patient and an English-speaking doctor hold a two-way
voice conversation through the app. **Real** speech recognition, translation and speech
generation run for Kannada, English and Hindi. No patient registration or EHR is required.

## Scope

**In:** audio capture (device selection, echo cancellation, noise suppression), WebSocket gateway,
turn handling + VAD, real adapters for ASR, language ID, MT and TTS (kn/en/hi), medical-term
safety layer, confidence and uncertainty warnings, doctor corrections, replay, pause/resume,
session history, glossary, consent capture for audio, the standalone translator UI, the
non-streaming `/process` fallback, and eval harness v1 with provider selection by measurement.

**Out:** scribe note generation (Phase 3). Remote/telemedicine peer-to-peer audio (later; see ADR-0008).

## Step 0: Provider evaluation (start first, run in parallel)

1. Build the synthetic golden set: at least 30 short clinical utterances per language (kn, hi, en)
   plus code-mixed (Kannada+English, Hindi+English), with drug names, doses, numbers and
   symptoms. Record with consenting volunteers or staff (no patients) and write reference
   transcripts and translations. Store audio outside git (object storage path in `.env`).
2. Implement adapters for at least **two candidates per capability** (see AI_PROVIDERS.md § 4).
3. Run `python -m app.ai.eval` and compare WER/CER, **medical-term error rate**, numeric fidelity,
   p50/p95 latency and cost per minute.
4. Choose defaults per language and write ADR-0013 "Phase 2 provider selection" with the report.
   Data-retention and residency terms for each chosen vendor are recorded there.

## Work breakdown

### 2.1 Data and consent
- [ ] Migrations: `translation_sessions`, `audio_sessions`, `transcripts`, `translations`, `translation_glossary`, `consent_records` (+ RLS).
- [ ] Consent API. Anonymous sessions record consent against the `translation_session_id`.
- [ ] Retention: audio not stored unless org policy and consent allow it. Beat task `purge_expired_audio`.

### 2.2 Real AI adapters
- [ ] ASR adapters (batch + streaming where supported), with word confidences mapped into `ASRResult`.
- [ ] Language ID (audio and text), restricted to session candidates, e.g. `{kn, en}`.
- [ ] MT adapters with glossary support where the vendor offers it.
- [ ] TTS adapters with a voice map per language, plus a format negotiation (opus/webm or mp3 for the browser).
- [ ] Each passes the shared contract suite (recorded fixtures) and the live smoke test (`RUN_LIVE_AI_TESTS=1`).

### 2.3 Medical-term safety layer (`app/ai/safety/`)
- [ ] Term detector: catalogue lookup (a seed list of common drugs in dev; full catalogue in Phase 4), regexes for numbers, units and frequencies (`mg|mcg|ml|g|IU|%`, `OD|BD|TDS|QID|SOS|HS`).
- [ ] Placeholder protect/restore around MT. Verify restoration, and raise `protected_term_altered` if it fails.
- [ ] Numeric/unit consistency check.
- [ ] Back-translation QE (configurable; skipped when latency budget is tight, which lowers the confidence band to `medium` at most).
- [ ] Confidence scoring → band + warnings. Low-confidence ASR tokens that look like drugs or doses → `[unclear]` span + `unclear_term` warning.
- [ ] Unit tests with tricky synthetic cases: "650 mg" vs "65 mg", "twice" vs "thrice", sound-alike drug names, Kannada numerals, code-mixed doses.

### 2.4 Realtime gateway (`app/realtime/`)
- [ ] `POST /translation/sessions/{id}/ws-ticket` + WS endpoint per API_DOCUMENTATION.md protocol.
- [ ] Per-turn buffering, server-side VAD/endpointing (`webrtcvad` or `silero-vad`), with a max-turn-length guard.
- [ ] Pipeline orchestrator: LangID → ASR → guard → MT → restore/check → QE → persist → emit → TTS → emit. MT and TTS for the previous turn must not block capture of the next.
- [ ] Partial transcripts streamed when the provider supports them.
- [ ] Backpressure, reconnect (resume by session ID + last sequence), per-session concurrency limit, pause/resume.
- [ ] Graceful degradation: TTS failure still delivers text. MT failure still shows the original with an error badge. Provider fallback per AI_PROVIDERS.md.
- [ ] Latency metrics per stage. Target to measure (not a promise): end-of-utterance → translated text p50 ≤ 2.5 s, → audio start p50 ≤ 4 s.

### 2.5 REST endpoints
- [ ] Session CRUD, pause/resume/end, `/process` (multipart fallback), `/text`, transcript GET, corrections (ASR and MT, originals kept), audio replay URL, languages, glossary (propose/approve).

### 2.6 Frontend: Live Translator (`/translator`)
- [ ] Setup panel: doctor language, patient language (or "Auto-detect" restricted to kn/hi/en), microphone selector (`enumerateDevices`), speaker test, consent step (notice shown in the patient's language; record verbal-witnessed or tap-to-agree).
- [ ] Capture: `getUserMedia({audio:{deviceId, echoCancellation:true, noiseSuppression:true, autoGainControl:true, channelCount:1}})` → AudioWorklet → PCM16 16 kHz frames → WS.
- [ ] Turn controls: two large buttons, **"Doctor speaking"** and **"Patient speaking"** (tap to start/stop, or hold), plus an optional hands-free VAD mode. Keyboard shortcuts.
- [ ] Always-visible recording indicator (red dot + "Recording" + timer), pause/resume, end session.
- [ ] Conversation view: two-column bubbles per turn, with original text (source language) and translation, confidence chip (High/Medium/Low), warning badges ("Uncertain translation, please confirm", "Number mismatch"), a `[unclear]` highlight, replay button, edit button (inline correction, original visible on hover/expand).
- [ ] Auto-play translated audio to the listener, with a playback queue and a mute toggle.
- [ ] Typed input fallback for either side.
- [ ] Session history list + read-only transcript view + export as text/PDF (bilingual).
- [ ] Mock banner when any capability is mocked.

### 2.7 Tests
- [ ] Unit: safety layer, confidence scoring, routing/fallback, VAD segmentation.
- [ ] Integration: WS protocol with mock providers (scripted audio → expected events), `/process` endpoint, corrections keep originals, consent required, audio not stored without consent, retention purge.
- [ ] AI validation: eval harness thresholds on the golden set for the chosen providers (fails CI if medical-term error or numeric fidelity regress; runs on demand or nightly with live credentials).
- [ ] Frontend: conversation bubble states, warning rendering, device selector.
- [ ] E2E (Playwright, fake media device `--use-file-for-fake-audio-capture` with synthetic WAVs, mock providers): Kannada patient turn → English text + audio event → doctor English turn → Kannada text → correction → history.

## Exit criteria (Workflow A)

- With real provider credentials, a live demo with synthetic scripts succeeds: Kannada ↔ English and Hindi ↔ English two-way, with audio both ways and no EHR or patient record.
- Uncertain translations and numeric mismatches are visibly flagged. Corrections are stored and originals kept.
- Eval report committed (metrics only, no audio) and ADR-0013 written.
- All tests green. Latency measured and reported.

## External credentials

API keys for the chosen ASR, LangID, MT and TTS vendors (see ADR-0013). Without them, everything runs on mocks and the phase is **not** accepted as Workflow A-complete.

## Kickoff prompt for Claude Code

> Read CLAUDE.md, AI_PROVIDERS.md, ARCHITECTURE.md § 5.1, docs/adr/0008 and
> docs/phases/PHASE_2_VOICE_TRANSLATION.md. Inspect the Phase 1 code. Start with Step 0 (adapters +
> eval harness), then 2.1–2.7 in order. Run tests after each step. Clearly report which
> capabilities are running on real providers and which on mocks.
