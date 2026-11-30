# Changelog

All notable changes to this project are documented here.
Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versioning: [SemVer](https://semver.org/).

## [Unreleased]

### Added: demo deployment on a shared VPS (clinic.wamigo.cloud)
- `docker-compose.shared-host.yml` overlay: the host's web server (OpenLiteSpeed) is the edge; web and API on
  127.0.0.1 only; memory caps per container; sized for 2 vCPU / 8 GB. LiteSpeed vhost in `infra/litespeed/`.
  DEPLOYMENT.md § 10. Synthetic data only.
- Demo seed accounts are now `admin@example.com`, `doctor@example.com`, … with one easy password (local stack only).

### Fixed: production compose
- Migrations granted privileges to `app_user` whatever `POSTGRES_APP_USER` said (the variable was not passed to
  the containers), so a differently named app role connected with no privileges. It is now passed to every service.
- The OpenAI settings (`OPENAI_API_KEY`, `OPENAI_MODEL`, `OPENAI_REASONING_EFFORT`) were not passed to the containers.
- The worker and beat inherited the API's health check (port 8000) and always showed unhealthy; the worker now
  answers a Celery ping and beat has none.
- The pinned MinIO image can no longer be pulled; pinned to the release the dev stack runs, loaded onto the host.

### Added: faster live turns, measured speech accuracy, clean text (ADR-0022)
- **Faster turns.** The transcript, the translation and the confidence are each sent as soon as they exist
  (`translation.final` with `checking`, then `translation.update`). The meaning check and the voice run side by
  side. The end-of-speech wait is about 520 ms (was 800 ms). Hands-free speaker pieces are recognised in parallel.
  On real Sarvam, from sending a turn: translation about 1.0 s, voice about 2.2 s (everything used to arrive
  together at 3.3 s).
- **Speech accuracy test set.** `python -m app.ai.eval speech` (`golden_speech.json`: 24 synthetic lines;
  en/kn/hi plus code-mixed; quiet and noisy) reports word errors, numbers, medicines, language, and English words
  kept in English letters.
- **Better recognition.**
  - `SARVAM_STT_MODE=auto`: `codemix` for Indian languages, so English words and medicine names stay in English
    letters (16/18, was 0/18); `transcribe` for English, so numbers stay digits.
  - Per-conversation key terms: the patient's medicines and allergies, the clinic glossary, the clinic's
    most-prescribed medicines, then common medicines (was the first 50 alphabetically).
- **Misheard medicine names** ("Salbutal") are flagged: "did the speaker mean Salbutamol? Please confirm"
  (`TranscriptOut.medicine_checks`). Never changed.
- **Microphone hint** on the speaker card: too quiet or too loud.
- **Clean text from natural speech.** Fillers and stumbles are taken out in the background by an LLM and checked
  in code (only words removed; numbers, medicines and negations kept). The result is stored in
  `transcripts.clean_text` (migration `0016`) and shown as "cleaned · show as heard"; the heard line is never
  changed. Notes and prescriptions drafted after a conversation use it. `TRANSCRIPT_TIDY=true|false`.

### Added (follow-ups across phases)
- Patient merge: `POST /patients/{id}/merge` (new `patient:merge` permission for org admins, step-up) re-points every
  record of the duplicate. It keeps the duplicate's MRN as an identifier and carries a legal hold across. The
  duplicate is hidden and answers 410 with the kept id. Includes a merge dialog with a side-by-side check.
- Translation glossary: propose and approve terms per language direction (`/translation/glossary`). Approved
  terms are applied through machine translation by masking, the same way medicine names are protected. Glossary
  page added.
- Hands-free translation: browser voice activity detection opens and closes turns. The server infers the speaker
  from the detected language, refuses unclear turns, and records `speaker_attribution` (ADR-0018). Detection is
  held while the app plays a translation.
- Translator auto-detect by default: a new conversation starts with the patient's language on Auto-detect, hands-free
  works with it (doctor's language → doctor, any other clearly detected language → patient), and typed messages
  default to "Auto (by language)".
- Live voice translation (ADR-0019): the hands-free button is now "Live". Speech is streamed to Sarvam's realtime
  speech-to-text while the person speaks, so captions appear as they talk, and each sentence is translated and
  spoken as soon as they pause. Silence is never sent. If streaming is refused or fails, the buffered audio is
  recognised the normal way, so no turn is lost. New `ai.stream()` (metered); the mock streams too.
- "Start conversation" on every patient page (ADR-0020): the conversation is saved in the patient's record (a
  consultation, patient language detected per turn). "Finish & draft records" drafts the clinical note
  (symptoms, history) and a prescription from the doctor's spoken orders; both stay drafts until the doctor
  checks and approves them. Translator conversations can also be listed per patient (`?patient_id=`, audited)
  and appear on the patient timeline.
- Fixed: the Celery worker failed every job after its first ("Event loop is closed"): each job now gets fresh
  database and Redis clients and closes them before its event loop ends.
- Fixed: with live captions, a speaker-button turn is recognised in that side's language (not auto-detect).
- Fixed: hands-free attributed a whole back-and-forth to one speaker when doctor and patient answered each other
  quickly. A hands-free turn is now cut at its pauses, each piece recognised with language detection, and each
  change of language becomes its own turn (ADR-0018 addendum). The conversation is shown in spoken order.
- Keyboard shortcuts for running a conversation without the mouse: ← patient speaking, → doctor speaking (press
  again to stop and translate), L Live on/off, M read aloud on/off, S stop the voice, R replay the last
  translation, T type a message, K pause/resume, Shift+E end or finish (Enter confirms, Esc cancels), Shift+S
  start a consultation after consent, ? list of shortcuts. Keys never fire while typing in a box; consent stays a
  click. Hints are shown on the buttons.
- OpenAI adapter for the LLM capability (ADR-0021): `AI_LLM_PROVIDER=openai` drafts clinical notes,
  prescriptions, discharge summaries and history answers with the owner's OpenAI key (strict structured output,
  verified quotes, `store=false`). Accepted on the live prescription golden set with `gpt-6.2-sol` (100%
  clarification recall, nothing filled in, no spurious questions) after prompt `rx_parse/v2` (brand names with a
  number, e.g. "Dolo 650", stay whole). Live runs: `LIVE_LLM=openai uv run pytest tests/ai_validation/test_rx_golden.py`.
- Conversation screen no longer grows with the conversation: it fills the window and only the turn list scrolls;
  controls stay at the top, the speaker buttons and typing box at the bottom; the newest turn stays in view unless
  the doctor scrolls up ("↓ N new" or End to jump back). On a consultation the note/prescription panel scrolls on
  its own. Turns are compact (translation, one-line original; Replay/Correct/details on hover or focus) while
  confidence, warnings, medicines and "speaker from language" stay visible. Patient view (F): the doctor's latest
  words in the patient's language, in large text, to show the patient.
- New look after the ClinicalVoice reference: blue for the doctor and primary actions, teal for the patient, slate
  page with white cards, 12 px corners, soft shadows. Sidebar grouped (Workspace / Records / Clinic) with a brand
  tile, a blue active pill and a Live AI / Mock AI note; top bar with the page title, clinic, a Live AI or Mock AI
  chip (the full "DEVELOPMENT ONLY — NOT REAL AI" banner stays while anything is mocked), settings and the
  doctor's initials; a one-line safety footer; a phone menu (the sidebar was unreachable on phones).
- Conversation: Doctor (blue, left, ←) and Patient (teal, right, →) speaker cards with their language, a live level
  wave, status and a round microphone; a swap button between them; doctor turns blue on the left, patient turns
  teal on the right. The arrow keys now follow the layout (← doctor, → patient).
- Accessibility and motion: text colours darkened where they fell below 4.5:1 on the new tints; every keyboard stop
  shows a focus ring; animations off for people who ask for reduced motion; keyboard hints hidden on phones.
- "Start conversation" asks how the visit goes: **Translate live** (different languages) or **Record only** (same
  language: recorded for the clinical note, nothing translated or read aloud; the default when the patient's
  recorded language is the doctor's). The record-only screen shows "Record only · no translation" and hides
  patient view, read-aloud and language swap; typed messages are added rather than translated. Sessions now
  report their `mode` (`translate` | `transcribe`).
- `DEMO_SKIP_CONSENT` (demonstrations with synthetic patients): no consent step before recording; a "DEMO MODE —
  patient consent is not asked" banner on every page; the API refuses to start with it on in production.
- Fixed: AI clients (OpenAI and Anthropic) were cached across event loops, so the second background job in a
  worker failed with "Event loop is closed"; one client per event loop now.
- Fixed: the note validator dropped a correct item when the note wrote a number as digits ("3 days") that the
  patient had said as a word ("three", "ಮೂರು", "तीन"). Spoken number words now count on the source side only.
- Note version compare: added, removed and changed items per section between any two versions.
- Department filters on consultation, prescription and discharge lists. A consultation's encounter records the
  doctor's department.
- Screen language (next-intl): English, Kannada and Hindi for the shell, sign-in, translator controls and
  settings. Kannada and Hindi are machine drafts and marked unreviewed.
- Platform console runs as a narrower database role with no access to clinical tables (ADR-0017).
- Isolation tests for background jobs, stored objects and WebSocket tickets across organizations.

### Fixed
- Two Playwright voice tests raced the microphone start with a fixed 1.5 s sleep (failed about one run in
  three). They now wait for the recording timer.

### Added (Phase 6.7: production readiness, not deployed)
- `/metrics` (Prometheus text format, internal network or `METRICS_TOKEN` only, no PHI in labels); Prometheus,
  Alertmanager and node-exporter in the production stack; 9 alert rules, each naming its runbook.
- Production compose file, production Nginx (TLS, HSTS, `/metrics` blocked), approval-gated deploy workflow
  (GitHub `production` environment plus `PRODUCTION_DEPLOY_ENABLED`), `deploy.sh` that backs up before migrating.
- Encrypted off-site backups (`age`, 7 daily / 4 weekly / 12 monthly) recording row counts; `restore.sh` restores
  into staging by default, compares row counts before switching, and needs two confirmations for production.
- Key rotation: several encryption keys by key id, plus `python -m app.cli.rotate_encryption_key` (resumable,
  dry run) to re-encrypt columns and re-wrap object keys; JWT verification with previous public keys by `kid`.
- `python -m app.cli.migrate`: upgrades the database, but skips when it is newer than the code (rollback).
- Runbooks (deploy, rollback, backup/restore and drills, key rotation, incident response, on-call, monitoring)
  and compliance documents (regulatory assessment for advisers, DPIA, processor tracker, pen-test plan,
  go-live checklist).

### Security (Phase 6.7)
- Nginx now overwrites `X-Forwarded-For` instead of appending. Uvicorn trusts the first entry, so a client could
  set its own IP and dodge per-IP rate limits (dev and prod configs and the custom-domain template).

### Fixed (Phase 6.7)
- The production database container now gets the application role's credentials (first start failed) and no
  longer creates a test database.
- The `BackupMissing` alert also fires when no backup has ever succeeded.

### Added (Phase 6: Enterprise SaaS)
- Plans with features and limits as data (no hardcoded prices), subscriptions with trials, entitlement checks,
  usage counters, manual-invoicing billing adapter, platform admin API and console, `create_super_admin` CLI.
- Departments, custom roles (permission picker, only permissions the admin holds), sessions and force logout,
  audit log viewer, shared note phrase templates.
- TOTP two-factor authentication with recovery codes, step-up on approvals, MFA policy for approvers.
- Data deletion with a second approver, legal hold, crypto-shredding and a hashed certificate; DPDP data export,
  correction requests and grievance contact; retention settings and purge runs; organization suspension.
- ClamAV upload scanning (fail-closed, required in production), CSP and HSTS, container image scan in CI.
- Per-organization AI provider settings limited to evaluated providers; reports (counts only).
- White-label branding with accessible colours and PDF letterhead, custom-domain Nginx template; partner API
  (OAuth client credentials, scopes, per-client rate limits; docs/PARTNER_API.md).
- Isolation test over every HTTP operation with a path id; load test driver and report (docs/load-test).

### Changed (Phase 6)
- The sync worker sends the PDF stored at approval instead of re-rendering it (17 times faster, exact artifact).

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
