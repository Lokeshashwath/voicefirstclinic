# Changelog

All notable changes to this project are documented here.
Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versioning: [SemVer](https://semver.org/).

## [Unreleased]

### Added (Phase 5: EHR integration)
- Integration engine (ADR-0007, ADR-0016): canonical model, connectors for FHIR R4, declarative REST, webhooks
  and HL7 v2; transactional outbox written in the approval transaction; worker with backoff, leases and
  error classification; idempotency across replays and crashes.
- Inbound staging and review: EHR patient search, staging with validation, link or create after the duplicate
  check, selected facts only; inbound webhooks (HMAC, replay window); HL7 ADT listener.
- SMART App Launch (PKCE) into a consultation; SMART Backend Services and OAuth client credentials for sync.
- Integrations screens, sync badges on approved documents, EHR search on the patients page in hybrid mode.
- Test EHR stack (HAPI FHIR + mock hospital API) and seed script; fake FHIR server for CI and E2E.

### Changed
- Changing the operating mode refreshes the session, so the menu updates immediately.

### Added (Phase 4: Prescriptions, discharge summaries, patient history)
- Medicine catalogue with per-command global-read RLS, trigram search, trusted vs fuzzy matching, unverified dev
  sample seeder, feeding the translation term guard (ADR-0014 proposed).
- Prescription dictation (text or voice) → structured items; deterministic parsers; LLM extracts the doctor's
  words only, every field grounded; 12 clarification types; allergy (name + class) and sourced dose checks;
  interaction check "unavailable" without a licensed source; signature + registration; approve gate in service
  and DB; PDF with allergies; templates; amendments; medications added to the patient on approval.
- Admissions and discharge summaries: 13 sections, record sections from code in the clinic's time zone, AI
  sections only from cited sources with a validator for dates, medicines and numbers; approval and PDF.
- Patient history: cited summary and Q&A with verified Claude citations; "not found" when unsupported.
- Screens for all of the above; dashboard counts; E2E Workflows C and D.

### Fixed
- Clinical documents show local time with a zone label (was bare UTC).
- Discharge record lines kept stable ids (editing no longer duplicated them).
- Soft-deleted allergies no longer trigger prescription warnings.

### Added (Phase 3: AI Medical Scribe)
- Consultations with per-consultation consent and capture through the Phase 2 pipeline (transcribe or translate mode).
- Anthropic Claude LLM adapter (structured output, refusal and error mapping; ADR-0015).
- Scribe: 13-section draft with provenance and source links, code-enforced validator, background drafting,
  section regenerate, suggestions, approve (If-Match) / reject / amend, immutable hashed versions.
- Encrypted object storage (envelope encryption), clinical PDFs with watermarked drafts, documents API.
- Consultation workspace, note editor with click-to-source, scribe queue, documents page, patient tabs.
- Playwright Workflow B (consent → record → draft → edit → approve → PDF).

### Fixed
- The request DB session committed after the response was sent: stale reads after a 200, and a failed commit
  still reported success. Sessions now commit before responding (regression test added).
- Consent no longer carries over between translation sessions of the same patient.
- E2E never reuses a dev API and always runs on mocks (no billed calls from the developer's `.env`).

### Changed
- PDFs use fpdf2 + HarfBuzz instead of WeasyPrint (ADR-0010 amended).

### Added (languages)
- All 11 languages Sarvam supports end to end: English, Hindi, Bengali, Gujarati, Kannada, Malayalam,
  Marathi, Odia (`or`), Punjabi, Tamil, Telugu. One registry (`app/core/languages.py`, `src/lib/languages.ts`);
  `SUPPORTED_LANGUAGES` selects which a deployment enables (default: all 11).
- Sarvam voice per language; digit normalization for every Indic script; Noto fonts for all scripts in PDFs.
- Consent notices for the 8 new languages, machine-drafted and marked unreviewed (`consent/notices.json`).
- Text-only tier, 12 languages: Assamese, Bodo, Dogri, Konkani, Kashmiri, Maithili, Manipuri, Nepali,
  Sanskrit, Santali, Sindhi, Urdu. Speech or text in and translation (Sarvam `sarvam-translate:v1`, picked
  per language pair); no spoken playback (turns return `text_only: true`, audio endpoint 404) and no text
  language ID (the language must be selected). Right-to-left display for Urdu and Kashmiri; fonts for
  Arabic, Meetei Mayek and Ol Chiki scripts in PDFs; digits in those scripts normalised; consent drafts
  for all 12, unreviewed. Language dropdowns group "Voice and text" and "Text only".
- Medicine-name placeholders are restored even when the translator translates the placeholder word.

### Changed (languages and safety)
- Medicine names are protected through machine translation (placeholders in, original spelling out).
- Tests force mock providers and blank vendor keys regardless of the developer's `.env`.

### Added (Phase 2: Standalone voice translator)
- Sarvam AI adapters for ASR (`saaras:v4`, auto language detection), text language ID, translation
  (`mayura:v1`, formal, international numerals) and TTS (`bulbul:v4-flash`), with error mapping and chunking.
- Medical-term safety layer: Kannada/Devanagari digit normalisation, dose/number fidelity (hard warning),
  medicine-name verification, back-translation chrF confidence bands.
- Translation sessions without a patient or EHR; per-session consent (notice in en/kn/hi; kn/hi drafts flagged);
  immutable original transcripts and machine translations with doctor corrections stored alongside.
- WebSocket gateway (one-time tickets, Origin check, ordered background turn processing) and REST fallbacks
  (`/process` upload, `/text`); encrypted 24 h TTS cache in Redis; no raw audio stored.
- Live Translator UI: consent, microphone selection with echo cancellation and noise suppression, AudioWorklet
  16 kHz PCM capture, doctor/patient turn buttons (D/P), recording indicator, confidence chips, warnings,
  medicines and doses list, replay, inline correction, pause/end, conversation history.
- Provider evaluation harness (`python -m app.ai.eval mt|asr`) with a synthetic clinical set.
- Migration `0002` (consent_records, translation_sessions, audio_sessions, transcripts, translations,
  translation_glossary; RLS on all).

### Fixed
- Audit and session rows no longer fail when the client address is not an IP (INET column).
- Auth rate limits are configurable (defaults unchanged) so automated end-to-end runs don't exhaust them.

### Added (Phase 1: Foundation)
- Backend (FastAPI, Python 3.12): typed config with production guards, structured JSON logging with PHI
  redaction, RFC 9457 errors, async SQLAlchemy, Alembic migration `0001`.
- Multi-tenancy: `organization_id` scoping in repositories, plus PostgreSQL row-level security on clinical
  tables. The app connects as a non-owner role without `BYPASSRLS`.
- Auth: registration with email verification, login with progressive lockout, Ed25519 JWT access tokens,
  rotating refresh cookies with reuse detection, CSRF double-submit, forgot/reset password, staff invites,
  disable user, Redis rate limiting.
- RBAC: 17 permissions, 5 system roles (super_admin, org_admin, doctor, nurse, receptionist).
- Patients: create, read, update and search (name trigram, MRN, phone blind index); encrypted contact
  fields (AES-256-GCM); per-org MRN sequence; duplicate detection with override audit; allergies,
  conditions and medications; timeline; patient access history.
- Audit log: append-only (the app role cannot UPDATE or DELETE), partitioned monthly.
- AI provider layer: six independent capability interfaces, env-based routing per capability, language,
  pair or task, fallback only on transient errors, usage metering with a price table, development-only
  mock adapters, production guard, shared adapter contract tests, `/ai/capabilities`.
- Dashboard summary (features from later phases show "available from phase N", never fake numbers).
- Frontend (Next.js 16, shadcn/ui on Base UI, TanStack Query): auth pages, app shell with 11-item
  navigation, mock-AI banner, dashboard, patient list/search/register/profile/edit with a live duplicate
  warning, allergies pinned in the patient header, settings (organization and staff).
- Infrastructure: Docker Compose dev stack (Postgres, Redis, Mailpit, MinIO, API, worker, beat, web, Nginx),
  API and web Dockerfiles (non-root), Celery maintenance tasks (monthly partitions, auth cleanup),
  `infra/scripts/dev-setup.sh`, GitHub Actions CI.
- Tests: 80 backend tests (94% coverage), 19 frontend tests, and 1 Playwright end-to-end test covering the
  Phase 1 workflow.

### Added (planning)
- 2026-11-27: Project planning documentation: README, CLAUDE.md working rules, ARCHITECTURE,
  AI_PROVIDERS (independent per-capability provider layer), DEVELOPMENT_PLAN, TASKS checklist,
  DATABASE_SCHEMA, API_DOCUMENTATION, SECURITY, DEPLOYMENT, INTEGRATION_GUIDE,
  phase build files (docs/phases/PHASE_1 … PHASE_6), ADRs 0001–0012, clinical safety,
  testing and UI guides.

<!-- Release entries will be added as phases complete:
## [0.1.0] - YYYY-MM-DD  Foundation
## [0.2.0] - YYYY-MM-DD  Standalone voice translator
## [0.3.0] - YYYY-MM-DD  AI medical scribe
## [0.4.0] - YYYY-MM-DD  Prescription + discharge
## [0.5.0] - YYYY-MM-DD  EHR integration (MVP complete)
## [1.0.0] - YYYY-MM-DD  Enterprise SaaS
-->
