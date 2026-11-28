# API Documentation (`/api/v1`)

The live, authoritative reference is the generated OpenAPI spec:
- Swagger UI: `/api/docs` · ReDoc: `/api/redoc` · JSON: `/api/openapi.json`
  (production: available only to authenticated admins, or disabled by `EXPOSE_API_DOCS=false`)

This document covers the conventions and the planned endpoint inventory by phase.
Keep it in sync with the code: every new endpoint gets a row here.

## 1. Conventions

| Topic | Rule |
|---|---|
| Base path | `/api/v1`. Breaking changes go to `/api/v2`. |
| Format | JSON, UTF-8. Request and response models are Pydantic. Unknown fields are rejected (`extra="forbid"`). |
| Auth | `Authorization: Bearer <access_token>` (15 min). Refresh happens through the `HttpOnly` cookie at `POST /auth/refresh`. |
| CSRF | Cookie-authenticated endpoints (`/auth/refresh`, `/auth/logout`) require the `X-CSRF-Token` header (double-submit). |
| Tenancy | Organization comes from the token. It is never accepted from the client for tenant-scoped resources. |
| IDs | UUID strings |
| Time | ISO 8601 UTC (`2026-11-27T10:15:00Z`) |
| Pagination | Cursor-based: `?limit=25&cursor=<opaque>` → `{ "items": [...], "next_cursor": "..." }` |
| Filtering/sorting | Explicit query parameters per endpoint (no generic query language) |
| Idempotency | `Idempotency-Key` header **required** on approve, sign, sync and generate endpoints. Replays return the original result. |
| Concurrency | Clinical documents use `If-Match: <version>`. Stale updates get `409 version_conflict`. |
| Rate limits | Redis sliding window per user and IP. Auth endpoints are stricter. `429` with `Retry-After`. |
| AI metadata | AI responses include `meta: { provider, model, is_mock, latency_ms, fallback_from }` per capability used |

### Errors (RFC 9457 `application/problem+json`)

```json
{
  "type": "https://docs.clinicalcopilot.local/errors/possible-duplicate",
  "title": "Possible duplicate patient",
  "status": 409,
  "code": "possible_duplicate",
  "detail": "A patient with similar details already exists.",
  "request_id": "req_01J...",
  "errors": [ { "field": "phone", "message": "..." } ],
  "extra": { "candidates": [ { "id": "...", "mrn": "...", "score": 85 } ] }
}
```

Standard codes: `validation_error` (422), `unauthorized` (401), `forbidden` (403),
`not_found` (404, also returned for other tenants' resources), `version_conflict` (409),
`possible_duplicate` (409), `consent_required` (409), `open_clarifications` (409),
`rate_limited` (429), `provider_unavailable` (503), `internal_error` (500, generic message only).

## 2. Endpoint inventory

### Phase 1: Auth, organizations, users, patients, dashboard, AI meta ✅ implemented

| Method | Path | Permission | Description |
|---|---|---|---|
| POST | `/auth/register` | public | Register a doctor + new organization (individual or clinic). Sends a verification email. |
| POST | `/auth/verify-email` | public | `{token}` |
| POST | `/auth/resend-verification` | public (rate-limited) | |
| POST | `/auth/login` | public | `{email, password}` → access token + refresh cookie |
| POST | `/auth/refresh` | cookie | Rotates the refresh token |
| POST | `/auth/logout` | auth | Revokes the session |
| POST | `/auth/forgot-password` | public | Always returns 202 (no account enumeration) |
| POST | `/auth/reset-password` | public | `{token, new_password}`. Revokes all sessions. |
| POST | `/auth/accept-invite` | public | `{token, password, full_name?}`. Activates an invited staff account. |
| GET | `/auth/me` | auth | Current user, org, roles, permissions |
| GET/PUT | `/organizations/current` | `org:manage` for PUT | Org profile, operating mode, retention settings |
| GET/POST | `/users` | `user:manage` | List or invite staff (doctor, nurse, receptionist, org_admin) |
| GET/PUT/DELETE | `/users/{id}` | `user:manage` | DELETE = disable (soft) |
| GET | `/roles` | `user:manage` | Roles + permissions |
| GET | `/patients` | `patient:read` | `?q=` (name, MRN like `P000123`, or phone), `?dob=`. Plain listing uses cursor pagination. Name searches return the 50 best matches ranked by similarity, with no cursor. |
| POST | `/patients` | `patient:write` | Duplicate check. `?confirm_not_duplicate=true` overrides (audited). |
| GET | `/patients/{id}` | `patient:read` | Profile + allergies, conditions, medications (audited read) |
| PUT | `/patients/{id}` | `patient:write` | |
| POST | `/patients/duplicates/check` | `patient:write` | Pre-check while typing |
| GET/POST | `/patients/{id}/allergies` · `/conditions` · `/medications` | read/write | Sub-resources (+ PUT/DELETE on `/{sub_id}`) |
| GET | `/patients/{id}/timeline` | `patient:read` | Merged chronological events (registration, allergies, conditions, medications; consultations and documents from Phase 3) |
| GET | `/patients/{id}/access-history` | `audit:read` | Who accessed this patient's data |
| GET | `/dashboard/summary` | auth | Widget counts (scoped to role) |
| GET | `/ai/capabilities` | auth | Configured provider per capability and language, `is_mock` flags |
| GET | `/audit-logs` | `audit:read` | Filter by actor, patient, action, date |
| GET | `/health/live` · `/health/ready` | public (no details in prod) | Liveness; readiness checks the database, migrations at head, and Redis |

### Phase 2: Translation (standalone-capable; patient optional) ✅ implemented

As built (differences from the original plan): consent is recorded per session at
`POST /translation/sessions/{id}/consent` (a generic `/consents` API arrives with patients' consultations in
Phase 3). `PATCH /translation/sessions/{id}` changes languages. `GET /translation/consent-notice` returns the
notice text per language (Kannada/Hindi flagged `reviewed: false` until reviewed). The glossary endpoints are
not built yet: the `translation_glossary` table exists, but Sarvam's API has no glossary input, so glossary
use waits for the eval results.


| Method | Path | Permission | Description |
|---|---|---|---|
| POST | `/translation/sessions` | `translation:use` | `{doctor_language, patient_language \| null, auto_detect, patient_id?, consultation_id?}` |
| GET | `/translation/sessions` | `translation:use` | History list |
| GET | `/translation/sessions/{id}` | `translation:use` | |
| POST | `/translation/sessions/{id}/pause` · `/resume` · `/end` | `translation:use` | |
| POST | `/translation/sessions/{id}/ws-ticket` | `translation:use` | One-time, 60-second ticket for the WebSocket |
| POST | `/translation/sessions/{id}/process` | `translation:use` | Non-streaming fallback: multipart audio `{speaker_role, language?}` → transcript + translation + TTS URL |
| POST | `/translation/sessions/{id}/text` | `translation:use` | Typed text → translation (+ TTS) |
| GET | `/translation/sessions/{id}/transcript` | `translation:use` | Full bilingual transcript with confidences and warnings |
| PATCH | `/translation/transcripts/{segment_id}` | `translation:use` | Correct the ASR text (original kept) |
| PATCH | `/translation/translations/{id}` | `translation:use` | Correct a translation (original kept), optional `propose_glossary: true` |
| GET | `/translation/translations/{id}/audio` | `translation:use` | Short-lived signed URL to replay TTS (regenerated if expired) |
| GET | `/translation/languages` | auth | Supported languages + per-capability coverage |
| GET/POST/PUT | `/translation/glossary` | `org:manage` to approve | Organization glossary |
| POST | `/consents` | `consultation:conduct` | Record consent (purpose, method, text version) |
| POST | `/consents/{id}/withdraw` | `consultation:conduct` | |

#### WebSocket: `GET /api/v1/ws/translation/{session_id}?ticket=<ticket>`

Client → server:
| Frame | Payload |
|---|---|
| binary | PCM16LE mono 16 kHz audio frame (20–40 ms) for the current turn |
| `{"type":"turn.start","speaker_role":"patient","language":"kn"\|null}` | Starts an utterance (push-to-talk or VAD-triggered) |
| `{"type":"turn.end"}` | Ends the utterance and triggers final ASR → MT → TTS |
| `{"type":"session.pause"}` / `{"type":"session.resume"}` | |
| `{"type":"ping"}` | keepalive |

Server → client:
| Message | Payload |
|---|---|
| `session.ready` | `{session_id, languages, capabilities, is_mock}` |
| `vad.speech_start` / `vad.speech_end` | when server-side VAD is enabled |
| `transcript.partial` | `{turn_id, text, language}` (if the provider streams) |
| `transcript.final` | `{segment_id, turn_id, speaker_role, language, language_confidence, text, asr_confidence, unclear_spans[]}` |
| `translation.final` | `{translation_id, segment_id, target_language, text, confidence, confidence_band, warnings[], protected_terms[]}` |
| `tts.ready` | `{translation_id, audio_url, duration_ms}`, or binary audio frames after `tts.chunk` headers |
| `error` | `{code, message, retryable}` (`provider_unavailable`, `unsupported_language`, `consent_required`, …) |
| `pong` | |

### Phase 3: Consultations, scribe, documents (as built)

A consultation owns a linked translation session (`translation_session_id`). Live capture reuses the Phase 2
endpoints with that id: `POST /translation/sessions/{translation_session_id}/ws-ticket`, the WebSocket, and
`/text`. When doctor and patient share a language the session runs in `transcribe` mode (no translation).

| Method | Path | Permission | Description |
|---|---|---|---|
| POST | `/consultations` | `consultation:conduct` | `{patient_id, doctor_language, patient_language, reason?}`. Creates the encounter, the consultation and its paused capture session. |
| GET | `/consultations` | `patient:read` | Filters: `patient_id`, `status`, `today`, `limit` |
| GET | `/consultations/{id}` | `patient:read` | Includes `consent_missing`, a patient brief with active allergies, and the notes |
| POST | `/consultations/{id}/consent` | `consultation:conduct` | `{granted, language_presented, method, witness_name?}`. Scoped to this consultation only. |
| POST | `/consultations/{id}/start` | `consultation:conduct` | `409 consent_required` until `audio_recording` and `ai_processing` are granted |
| POST | `/consultations/{id}/pause` · `/resume` | `consultation:conduct` | |
| POST | `/consultations/{id}/stop` | `consultation:conduct` | `{generate_note}` → `{consultation, note_id}`. Drafting runs as a background job. |
| POST | `/scribe/generate` | `note:edit` | `{consultation_id}` → `202` note with `generation_status: pending` |
| GET | `/scribe/queue` | `note:edit` | Drafts waiting for review |
| GET | `/scribe/{id}` | `patient:read` | Note, content, status, version, `generation_status`, `ai_meta`. Sends `ETag: "<version>"`. |
| PUT | `/scribe/{id}` | `note:edit` | `{content, change_summary}`. **`If-Match` required** (`428` if missing, `409 version_conflict` if stale). New version. |
| POST | `/scribe/{id}/sections/{section}/regenerate` | `note:edit` | `If-Match`. Regenerates one section; doctor-edited items are kept. |
| POST | `/scribe/{id}/suggestions/{sid}/accept` · `/dismiss` | `note:edit` | `If-Match`. Accepting adds the item as `doctor_confirmed`. |
| POST | `/scribe/{id}/approve` | `note:approve` | `If-Match` (approves exactly the version the doctor saw). Idempotent. Stores the encrypted final PDF. |
| POST | `/scribe/{id}/reject` | `note:approve` | `{reason}` |
| POST | `/scribe/{id}/amend` | `note:approve` | New draft linked to the approved note (`amends_note_id`) |
| GET | `/scribe/{id}/versions` | `patient:read` | `?include_content=` Immutable, hashed version history |
| GET | `/scribe/{id}/pdf` | `document:read` | Approved → stored final PDF. Draft → rendered with a "DRAFT, NOT APPROVED" watermark. |
| GET | `/documents` | `document:read` | `?patient_id=&limit=` |
| GET | `/documents/{id}/download` | `document:read` | Decrypted file, streamed; every download is audited |

Planned but not built in Phase 3: document upload, delete and signed URLs (Phase 4+), the generic `/consents`
API (consent is recorded per consultation or translation session), and a dedicated consultation WebSocket
(the translation WebSocket is reused).

**Translation changes in this phase:** `GET /translation/languages` now lists 23 languages with `voice` and
`rtl` flags (`tts: null` for text-only languages). Turn results carry `text_only: true` when the listener's
language has no spoken playback, and `GET /translation/translations/{id}/audio` answers `404` for those.

### Phase 4: Prescriptions, medicines, discharge, history (as built)

Every change to a prescription or discharge summary needs `If-Match: "<version>"` (`428` if missing, `409
version_conflict` if stale); responses carry `ETag`. Approval is refused with `409 approval_blocked` and the
reasons in `extra.blockers`.

**Doctor profile**

| Method | Path | Permission | Description |
|---|---|---|---|
| GET · PUT | `/users/me/doctor-profile` | signed-in doctor | Registration number, council, specialization, qualifications; `has_signature` |
| GET · PUT | `/users/me/signature` | signed-in doctor | PNG or JPEG up to 300 KB, stored encrypted; required to sign |

**Medicine catalogue**

| Method | Path | Permission | Description |
|---|---|---|---|
| GET | `/medicines?q=&limit=` | `rx:draft` | Trigram search over generic, brand, synonyms. `matched_on`: generic/brand/synonym/fuzzy; `unverified_source` for the dev sample |
| GET | `/medicines/{id}` | `rx:draft` | |
| POST | `/medicines` | `org:manage` | Organization-local entry (`409` if it already exists) |

**Prescriptions**

| Method | Path | Permission | Description |
|---|---|---|---|
| POST | `/prescriptions` | `rx:draft` | `{patient_id, consultation_id?, encounter_id?}` → empty draft |
| GET | `/prescriptions?patient_id=&consultation_id=` | `patient:read` | With patient name/MRN and a `summary` (open questions, unverified items, unacknowledged warnings, blockers, `can_approve`) |
| GET | `/prescriptions/{id}` | `patient:read` | |
| POST | `/prescriptions/{id}/dictation` | `rx:draft` | `{text, language}` → items parsed from the doctor's words (prompt `rx_parse/v1`), clarifications, checks |
| POST | `/prescriptions/{id}/dictation/audio` | `rx:draft` | Multipart audio (≤ 60 s): transcribed (not stored), then parsed |
| PUT | `/prescriptions/{id}` | `rx:draft` | `{items: [ItemEdit], diagnosis_text?, general_instructions?, follow_up_text?}`. Editing an item resets it to unverified and re-runs matching and checks |
| POST | `/prescriptions/{id}/items/{item}/clarifications/{c}/resolve` | `rx:draft` | `{option_index}` |
| POST | `/prescriptions/{id}/items/{item}/verify` | `rx:sign` | Refused while the item has open questions |
| POST | `/prescriptions/{id}/items/{item}/warnings/{w}/acknowledge` | `rx:sign` | `{reason}` (≥ 5 chars), audited |
| POST | `/prescriptions/{id}/approve` | `rx:sign` | Sign: all items verified, no open questions, hard warnings acknowledged, registration + signature. DB CHECK enforces the same. Adds medications to the patient, stores the PDF |
| POST | `/prescriptions/{id}/reject` · `/amend` | `rx:sign` | Amendment re-verifies every item |
| GET | `/prescriptions/{id}/versions` · `/pdf` | `patient:read` · `document:read` | Draft PDF is watermarked |
| GET · POST | `/prescriptions/templates` | `rx:draft` | `{name, prescription_id, shared}` |
| POST | `/prescriptions/{id}/apply-template/{tid}` | `rx:draft` | Items arrive unverified |

**Admissions and discharge summaries**

| Method | Path | Permission | Description |
|---|---|---|---|
| POST | `/encounters` | `patient:write` | Admit: `{patient_id, admitted_at, ward_bed?, admission_reason?, admission_diagnosis_text?}`; future times refused |
| GET | `/encounters?patient_id=` | `patient:read` | Inpatient admissions |
| GET · PATCH | `/encounters/{id}` | `patient:read` · `patient:write` | PATCH refused after discharge |
| POST | `/encounters/{id}/discharge` | `patient:write` | `{discharged_at, discharge_condition}`; not before admission, not in the future |
| POST | `/discharge` | `discharge:draft` | `{encounter_id}` → draft (`409` if a draft exists for the admission) |
| GET | `/discharge?patient_id=&encounter_id=` · `/discharge/{id}` | `patient:read` | Drafts show the record as it is now; `blockers` |
| POST | `/discharge/{id}/dictation` · `/dictation/audio` | `discharge:draft` | Discharge instructions (a citable source) |
| POST | `/discharge/{id}/generate` | `discharge:draft` | `202`; background draft (prompt `discharge_draft/v1`); doctor items survive a redraft |
| PUT | `/discharge/{id}` | `discharge:draft` | `{sections: {key: [{id?, text}]}}`; record sections refused |
| POST | `/discharge/{id}/approve` · `/reject` · `/amend` | `discharge:approve` | Approve needs the discharge recorded and registration + signature |
| GET | `/discharge/{id}/versions` · `/pdf` | `patient:read` · `document:read` | |

**Patient history**

| Method | Path | Permission | Description |
|---|---|---|---|
| POST | `/patients/{id}/history/summary` | `patient:read` | Allergies, current medications, diagnoses, consultations, investigations, hospitalizations, timeline; every item has `sources` |
| POST | `/patients/{id}/history/ask` | `patient:read` | `{question}` → `statements[{text, citations[{record_id, record_type, title, href, quote}]}]`, or `not_found` with "Not found in this patient's records." Unverifiable statements are dropped (`dropped_unverified`). The question is not logged |

Not built in Phase 4: the planned `/prescriptions/generate` one-shot endpoint (replaced by create + dictation),
`/encounters/{id}/discharge` instruction segment IDs from the Phase 2 pipeline (discharge instructions are
dictated on the summary), dose-rule administration endpoints (rules are loaded with a cited source by the
owner role), and drug-interaction checks (no licensed source configured: the check reports "unavailable").

### Phase 5: Integrations

| Method | Path | Permission | Description |
|---|---|---|---|
| GET | `/integrations` | `integration:manage` | Connections + health |
| POST | `/integrations` | `integration:manage` | Create a connection (credentials encrypted, never returned) |
| GET/PUT/DELETE | `/integrations/{id}` | `integration:manage` | DELETE = disable |
| POST | `/integrations/{id}/test` | `integration:manage` | Connectivity + auth + capability discovery |
| GET | `/integrations/{id}/capabilities` | `integration:manage` | Discovered resources and interactions |
| GET/PUT | `/integrations/{id}/mappings` | `integration:manage` | Field mappings (versioned) |
| POST | `/integrations/{id}/mappings/validate` | `integration:manage` | Dry run against sample data |
| POST | `/integrations/{id}/sync` | `sync:approve` | `{resource_type, resource_id}` → queue an approved document (rejects drafts) |
| GET | `/integrations/{id}/jobs` | `integration:manage` | Filter by status |
| POST | `/integrations/jobs/{job_id}/retry` · `/cancel` | `integration:manage` | |
| GET | `/integrations/jobs/{job_id}/logs` | `integration:manage` | |
| GET | `/integrations/{id}/patients/search` | `patient:read` | Search the external EHR (hybrid/integrated) |
| POST | `/integrations/{id}/patients/import` | `patient:write` | Stage → link or create a local patient (duplicate check) |
| GET | `/integrations/external-records` | `patient:read` | Staged inbound records awaiting review |
| POST | `/integrations/external-records/{id}/link` · `/reject` | `patient:write` | |
| GET | `/integrations/smart/launch` · `/smart/callback` | public (OAuth flow) | SMART App Launch |
| POST | `/webhooks/inbound/{connection_id}` | HMAC signature | Inbound webhook receiver |

### Phase 6: Enterprise

| Method | Path | Permission | Description |
|---|---|---|---|
| GET/POST/PUT | `/departments` | `org:manage` | |
| GET | `/plans` | auth | Available plans (prices from DB) |
| GET/PUT | `/subscription` | `billing:manage` | |
| GET | `/usage` | `billing:manage` | Usage by metric and period |
| GET/PUT | `/settings/ai-providers` | `org:manage` | Per-org provider overrides (enterprise) |
| GET/PUT | `/settings/retention` | `org:manage` | |
| POST | `/data-deletion-requests` · `/{id}/approve` · `/{id}/execute` | `org:manage` + second approver | |
| POST | `/auth/mfa/setup` · `/mfa/verify` · `/mfa/disable` | auth | TOTP |
| GET | `/reports/{report_key}` | `audit:read` / `org:manage` | Consultations, approvals turnaround, AI usage, sync health |
| `/admin/*` | | `super_admin` | Platform tenant management (separate router, separate DB role) |
