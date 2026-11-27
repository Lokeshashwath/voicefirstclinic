# ADR-0005: Audio is consent-gated, stored separately, ephemeral by default

- **Status:** Accepted
- **Date:** 2026-11-27

## Context
Consultation audio is highly sensitive and rarely needed after transcription. The specification forbids indefinite storage and requires consent.

## Decision
- No recording starts without `audio_recording` + `ai_processing` consent.
- By default audio is processed in memory and streamed to providers, then **not stored** (`audio_sessions.retained=false`, metadata only).
- Storage happens only if the org sets `audio_retention_days > 0` **and** the patient gives `audio_retention` consent. Objects are app-encrypted in object storage (ADR-0012), never in the database. `retain_until` is enforced by a purge job, and every purge is audited.
- TTS audio is cached for 24 hours for replay, then expires.

## Consequences
- Lower privacy risk and storage cost.
- Without retained audio, transcripts can't be re-processed later. The original transcripts remain the verification source.
