# Task Checklist

Update this file as work progresses. Detailed sub-tasks live in each phase build file.
Legend: `[ ]` todo · `[~]` in progress · `[x]` done · `[!]` blocked (add the reason)

**Current phase:** Phase 1: Foundation, implemented on branch `phase-1-foundation` and awaiting owner review. Next: Phase 2.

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
- [ ] 2.0 Golden set + ≥2 candidate adapters per capability + eval → ADR-0013 provider selection
- [ ] 2.1 Translation/audio/transcript/consent tables + retention purge
- [ ] 2.2 Real ASR, LangID, MT, TTS adapters (kn/en/hi)
- [ ] 2.3 Medical-term safety layer + confidence/warnings
- [ ] 2.4 Realtime WS gateway + VAD + pipeline + degradation
- [ ] 2.5 REST endpoints (sessions, process, text, corrections, replay, glossary)
- [ ] 2.6 Live Translator UI
- [ ] 2.7 Tests incl. E2E with fake audio; eval thresholds
- [ ] Workflow A accepted with real providers → tag `v0.2.0`

## Phase 3: AI Medical Scribe (Priority 2) → [build file](docs/phases/PHASE_3_MEDICAL_SCRIBE.md)
- [ ] 3.1 Encounter/consultation/note/version/document tables + ClinicalDocumentService
- [ ] 3.2 Consultations + consent gate + WS recording
- [ ] 3.3 LLM adapter + extraction prompt + post-validator + Celery job + section regenerate
- [ ] 3.4 Review, suggestions, approve/reject/amend, versions/diff
- [ ] 3.5 PDF (Kannada/Devanagari fonts) + documents API
- [ ] 3.6 Consultation workspace + note editor UI
- [ ] 3.7 Tests incl. hallucination and prompt-injection checks; E2E
- [ ] Workflow B accepted → tag `v0.3.0`

## Phase 4: Prescription & Discharge (Priority 3) → [build file](docs/phases/PHASE_4_PRESCRIPTION_DISCHARGE.md)
- [ ] 4.1 Medicine catalogue + ADR-0014 data source
- [ ] 4.2 Dictation → structured items + ambiguity detector + clarifications
- [ ] 4.3 Allergy, dose, interaction (licensed source interface) validation
- [ ] 4.4 Signature, approve gate, Rx PDF, templates
- [ ] 4.5 Discharge summary generation + validator + PDF
- [ ] 4.6 History summarizer + cited Q&A
- [ ] 4.7 UI panels and pages
- [ ] 4.8 Tests; E2E Workflows C and D
- [ ] Workflows C + D accepted → tag `v0.4.0`

## Phase 5: EHR Integration (Priority 4) → [build file](docs/phases/PHASE_5_EHR_INTEGRATION.md)
- [ ] 5.1 Canonical model, connector SDK, contract suite
- [ ] 5.2 Outbox + sync worker + retry + idempotency
- [ ] 5.3 FHIR R4 connector + SMART
- [ ] 5.4 REST connector + mapping engine
- [ ] 5.5 Webhooks
- [ ] 5.6 HL7 v2 (MLLP)
- [ ] 5.7 Operating-mode behaviours
- [ ] 5.8 Integrations dashboard UI
- [ ] 5.9 Tests; E2E Workflows E and F
- [ ] MVP complete → tag `v0.5.0`

## Phase 6: Enterprise SaaS → [build file](docs/phases/PHASE_6_ENTERPRISE_SAAS.md)
- [ ] 6.1 Plans, subscriptions, entitlements, usage
- [ ] 6.2 Departments, admin console, shared templates
- [ ] 6.3 MFA, deletion workflow, retention admin, DPDP requests, scanning, super admin
- [ ] 6.4 Per-org AI overrides, reports
- [ ] 6.5 White-label, partner API access
- [ ] 6.6 Extended isolation suite, load test
- [ ] 6.7 Compliance assessment, DPAs, runbooks, monitoring, **approved** production deploy → `v1.0.0`

## Decisions for the owner to confirm
- [ ] Product/brand name and domain (working name: "AI Clinical Copilot")
- [ ] Which AI vendors to trial in Phase 2 (accounts and API keys for ≥2 per capability)
- [ ] LLM vendor and data-retention terms acceptable for clinical data
- [ ] Licensed drug-interaction data source (Phase 4)
- [ ] VPS provider and region (data residency in India?)
- [ ] Billing provider (Phase 6)
