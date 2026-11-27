# ADR-0008: Realtime voice: WebRTC capture + WebSocket transport, turn-based pipeline

- **Status:** Accepted
- **Date:** 2026-11-27

## Context
The primary scenario is a doctor and patient in the same room sharing one device (or two devices on one session). We need echo cancellation, noise suppression and microphone selection, plus low latency to the AI pipeline. The specification lists WebRTC and WebSockets.

## Decision
- Capture with the browser's WebRTC media stack: `getUserMedia` with `echoCancellation`, `noiseSuppression`, `autoGainControl` and `deviceId` selection. An AudioWorklet encodes PCM16 16 kHz mono frames.
- Transport over an authenticated **WebSocket** (one-time ticket) to the FastAPI realtime gateway: JSON control messages plus binary audio frames.
- **Turn-based** conversation: explicit "Doctor speaking" / "Patient speaking" turns (reliable speaker attribution), with optional server-side VAD for hands-free mode and provider diarization where supported.
- Streaming ASR when the provider supports it, otherwise segment-level ASR at end of utterance.
- The non-streaming REST `/process` endpoint is a fallback for poor networks.

## Alternatives considered
- **Full WebRTC peer connection + SFU (e.g. LiveKit):** needed for remote telemedicine with two remote parties, but unnecessary complexity for in-room use. Reserved as a later extension behind the same pipeline.
- **Pure REST uploads:** simpler, but higher latency and no partial transcripts.

## Consequences
- Simple infrastructure (Nginx WebSocket upgrade only).
- Speaker attribution depends on the turn buttons in manual mode. That is acceptable, and safer than diarization guesses.
