# Task Checklist

Update this file as work progresses. Detailed sub-tasks live in each phase build file.
Legend: `[ ]` todo · `[~]` in progress · `[x]` done · `[!]` blocked (add the reason)

**Current phase:** Phase 2: Voice translator, implemented on branch `phase-2-translator` (built on `phase-1-foundation`). It runs on mocks until `SARVAM_API_KEY` is set. Workflow A acceptance with real Sarvam audio is pending the key.

## Phase 0: Planning
- [x] Master specification reviewed
- [x] Architecture, roadmap, schema, API, security, deployment, integration docs
- [x] ADRs 0001–0012
- [x] Phase build files 1–6
- [ ] Owner review of planning docs (decisions to confirm are listed below)

## Phase 1: Foundation → [build file](docs/phases/PHASE_1_FOUNDATION.md)
- [x] 1.1 Repository, tooling, Docker dev stack, CI skeleton
- [x] 1.2 Backend core (config, logging, errors, db, tenancy, security, permissions, rate limit, crypto, health)
- [x] 1.3 Database: Phase 1 migrations, RLS, roles, seeds
- [x] 1.4 Auth + organizations + staff invites
- [x] 1.5 Patients (CRUD, search, duplicates, allergies/conditions/meds, timeline, access history)
- [x] 1.6 AI provider framework (interfaces, registry/routing, mocks, prod guard, metering, contracts)
- [x] 1.7 Dashboard v0
- [x] 1.8 Frontend shell, auth, patients, settings, dashboard
- [~] 1.9 Tests: unit, integration, tenant isolation, E2E (all passing locally); CI workflow written, not yet run on GitHub
- [~] 1.10 Docs + phase report done; tag `v0.1.0` after owner review and a green CI run
- [ ] Phase 1 follow-ups: wire `next-intl` (Kannada/Hindi UI strings), role-editing UI for staff (API exists), patient merge workflow (column exists)

## Phase 2: Standalone Voice Translator (Priority 1) → [build file](docs/phases/PHASE_2_VOICE_TRANSLATION.md)
- [x] 2.0 Owner chose Sarvam AI (ADR-0013). Eval harness built and **run live on 2026-11-28** (results in the Phase 3 report). Pass thresholds still to be set with a clinician
- [x] 2.1 Translation/audio/transcript/consent tables (migration 0002, RLS). Audio is not stored, so there is nothing to purge yet
- [x] 2.2 Sarvam adapters: ASR, LangID, MT, TTS (tested against a documented-shape fake; live test pending key)
- [x] 2.3 Medical-term safety layer: numeric/dose fidelity, medicine names, back-translation confidence, warnings
- [x] 2.4 WebSocket gateway, turn pipeline, graceful degradation (TTS failure keeps text). Server-side VAD/hands-free mode not built: push-to-talk turns only
- [x] 2.5 REST endpoints (sessions, consent, process, text, transcript, corrections, replay). Glossary deferred
- [x] 2.6 Live Translator UI (consent, mic select, turn buttons + shortcuts, REC indicator, bubbles, warnings, replay, correction, pause/end, history)
- [x] 2.7 Tests: 123 backend, 24 frontend, Playwright E2E with fake microphone. Eval thresholds to be set from the first live run
- [ ] Workflow A accepted with real providers: key added and providers switched to Sarvam; still needs a live bilingual demo and the Sarvam data settings → tag `v0.2.0`
- [ ] Phase 2 follow-ups: hands-free VAD mode, glossary, next-intl UI strings, native-speaker review of all 22 consent drafts and the golden set, golden-set items for the 20 new languages, number words in the numeric check (owner decision), confidence-band calibration with a clinician

## Phase 3: AI Medical Scribe (Priority 2) → [build file](docs/phases/PHASE_3_MEDICAL_SCRIBE.md)
- [x] 3.1 Encounter/consultation/note/version/document tables (migration 0003, RLS, append-only versions) + document lifecycle service. Participants and observations deferred
- [x] 3.2 Consultations + consent gate (scoped per consultation) + recording through the Phase 2 pipeline (transcribe or translate mode)
- [x] 3.3 Anthropic LLM adapter (ADR-0015) + extraction prompt + code-enforced validator + background job + section regenerate
- [x] 3.4 Review, suggestions, approve/reject/amend, immutable hashed versions, If-Match on every edit. Version diff view not built (history list only)
- [x] 3.5 PDF with fonts for all 23 languages (fpdf2 + HarfBuzz, ADR-0010 amended) + encrypted documents API
- [x] 3.6 Consultation workspace, note editor (provenance chips, click-to-source), queue, documents, patient tabs
- [x] 3.7 Tests: 162 backend (incl. fabricated items, number mismatch, prompt injection), 26 frontend, 3 E2E incl. Workflow B
- [x] Languages widened to 23: 11 voice + 12 text-only (Sarvam coverage)
- [ ] Workflow B accepted: needs `ANTHROPIC_API_KEY`, a live run on synthetic consultations and clinician review → tag `v0.3.0`

## Phase 4: Prescription & Discharge (Priority 3) → [build file](docs/phases/PHASE_4_PRESCRIPTION_DISCHARGE.md)
- [x] 4.1 Medicine catalogue (migration 0004, per-command global-read RLS, trigram search, exact/synonym/fuzzy matching, org-local entries, unverified dev sample + seeder, feeds the translation term guard). ADR-0014 proposed: production source is an owner decision
- [x] 4.2 Dictation (text or audio) → structured items: LLM extracts the doctor's words only, every field grounded in the dictation; ambiguity detector with 12 clarification types; golden set recall 100%
- [x] 4.3 Allergy (name + class) and sourced dose-rule checks (none shipped: "No dose rule available"); interaction check reports "unavailable" until a licensed source is configured
- [x] 4.4 Doctor profile + encrypted signature, approve gate (service + DB CHECK on the content itself), Rx PDF, patient medications on approval, templates, amend. UI pending (4.7)
- [x] 4.5 Admissions API (admit, discharge with condition) + discharge summaries: 13 sections, record sections from code (dates never generated), AI sections only from cited sources (admission, conditions, approved notes and prescriptions, dictation), validator (fabricated dates, unsourced medicines, numbers, source types), background draft job, edits survive redraft, approve + PDF. UI pending
- [x] 4.6 History summary (code-built, cited; LLM consultation lines validated) + cited Q&A (Claude document citations; every quote verified in its record, numbers checked; not found otherwise; one patient per query)
- [x] 4.7 UI: prescription editor, prescriptions list/detail, doctor profile + signature, admissions tab, discharge summary editor and list, History tab (patient profile + consultation), dashboard counts
- [x] 4.8 Tests: 248 backend (parsing, ambiguity golden set at 100% recall, fabricated LLM output, approve gate in API and DB, discharge validator, history citations and isolation), 26 frontend, 5 E2E workflows
- [ ] Workflows C + D accepted → tag `v0.4.0`. Exit criteria pass on mocks; owner decisions pending: medicine data source (ADR-0014), licensed interaction source, and live LLM review (with Phase 3)

## Phase 5: EHR Integration (Priority 4) → [build file](docs/phases/PHASE_5_EHR_INTEGRATION.md)
- [x] 5.1 Canonical model + converters, connector protocol/registry/error kinds, credential encryption, token cache, connection test, capability storage (migration 0007)
- [x] 5.2 Outbox via approval hook (same transaction), manual sync, worker (SKIP LOCKED claim + lease, backoff + jitter, max attempts, error classification, sanitized logs, audit), idempotency keys, auth errors set the connection to error
- [x] 5.3 FHIR R4: discovery (R4 only), patient search/read and bundle fetch with strict validation, Composition Bundle or DocumentReference + PDF, MedicationRequest per item, conditional create; auth none/basic/bearer/OAuth client credentials/SMART Backend Services; SMART App Launch (EHR + standalone, PKCE) into a consultation. `$match` not built (ADR-0016)
- [x] 5.4 REST: declarative endpoints, versioned mappings, fixed transform library, dry run; mock hospital API
- [x] 5.5 Webhooks: signed outbound events (stable event ids); inbound receiver with signature + 5-minute window, staged
- [x] 5.6 HL7 v2: MDM^T02 over MLLP with ACK and control-id idempotency; MLLP listener for ADT A01/A03/A04/A08
- [x] 5.7 Operating modes: integrations only in hybrid/integrated; EHR search on the patients page; import-linter keeps the clinical core independent
- [x] 5.8 UI: hub (summary, connections, jobs with logs/retry/cancel, import, review queue), setup wizard, connection page (test, capabilities, sync policy, endpoints, mappings + dry run), staged review, sync badges
- [x] 5.9 Tests: 38 integration/unit tests (fake FHIR, mock hospital, webhook receiver, MLLP peer), E2E Workflows E and F + SMART launch; opt-in HAPI contract test
- [ ] MVP complete → tag `v0.5.0` after the owner reviews the Phase 5 report (and Phases 2–4 are accepted live)

## Phase 6: Enterprise SaaS → [build file](docs/phases/PHASE_6_ENTERPRISE_SAAS.md)
- [ ] 6.1 Plans, subscriptions, entitlements, usage
- [ ] 6.2 Departments, admin console, shared templates. Custom roles: give `roles` global-read RLS like `medicine_catalogue` (the RLS coverage test exempts it until then)
- [ ] 6.3 MFA, deletion workflow, retention admin, DPDP requests, scanning, super admin
- [ ] 6.4 Per-org AI overrides, reports
- [ ] 6.5 White-label, partner API access
- [ ] 6.6 Extended isolation suite, load test
- [ ] 6.7 Compliance assessment, DPAs, runbooks, monitoring, **approved** production deploy → `v1.0.0`

## Decisions for the owner to confirm
- [ ] Product/brand name and domain (working name: "AI Clinical Copilot")
- [x] AI vendor for Phase 2: **Sarvam AI** (owner decision 2026-11-27)
- [x] Provide `SARVAM_API_KEY` (added to `.env` by the owner, 2026-11-28)
- [ ] Provide `ANTHROPIC_API_KEY` and set `AI_LLM_PROVIDER=anthropic` (Phase 3 scribe; see ADR-0015)
- [ ] Sarvam workspace: set Model API retention to 0 days, turn model training off, request the DPA (ADR-0013)
- [ ] LLM vendor and data-retention terms acceptable for clinical data (ADR-0015 lists what to confirm; a Sarvam LLM adapter is the single-vendor alternative)
- [ ] Number words ("three", "ಮೂರು", "twice") counted as equal to digits in the numeric check? Removes false warnings, loosens the check slightly
- [ ] Licensed drug-interaction data source (Phase 4)
- [ ] VPS provider and region (data residency in India?)
- [ ] Billing provider (Phase 6)
