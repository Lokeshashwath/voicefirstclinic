# Development Plan & Roadmap

The build is incremental. Each phase ends with a **working, tested, demonstrable
product** and a phase report. The order follows the MVP priorities:

| MVP priority | Capability | Phase |
|---|---|---|
| (prerequisite) | Foundation + AI provider layer | **1** |
| **Priority 1** | Standalone voice translator: Kannada ↔ English ↔ Hindi with real ASR + TTS | **2** |
| **Priority 2** | AI Medical Scribe: consent-gated recording → structured clinical notes | **3** |
| **Priority 3** | Prescription + discharge generator: voice drafting, doctor approval | **4** |
| **Priority 4** | EHR integration engine: FHIR + REST first, then legacy connectors | **5** |
| (scale) | Enterprise SaaS hardening | **6** |

Phase 1 is deliberately lean. It builds only what the translator and scribe need
(auth, tenancy, patients, audit, the provider framework), so a usable translator
arrives early.

---

## Release milestones

| Release | Contains | Acceptance workflow |
|---|---|---|
| `v0.1.0` Foundation | Phase 1 | Register → login → add patient → dashboard (mock AI clearly labelled) |
| `v0.2.0` Translator | Phase 1–2 | **Workflow A**: Kannada patient ↔ English doctor, two-way voice, no EHR |
| `v0.3.0` Scribe | Phase 1–3 | **Workflow B**: consult → notes → edit → approve → PDF, no EHR |
| `v0.4.0` Rx + Discharge | Phase 1–4 | **Workflows C + D** |
| `v0.5.0` **MVP complete** | Phase 1–5 | **Workflows E + F**: test EHR via FHIR, sync, offline resilience |
| `v1.0.0` Commercial | Phase 1–6 | Multi-tenant SaaS, subscriptions, hardening, production deploy (with approval) |

## Phase overview

| Phase | Build file | Main deliverables |
|---|---|---|
| 1 | [PHASE_1_FOUNDATION.md](docs/phases/PHASE_1_FOUNDATION.md) | Monorepo, Docker dev stack, DB + migrations, auth (register/login/logout/verify/reset), orgs, RBAC, tenancy + RLS, audit log, patients (CRUD, search, duplicates), dashboard shell, **AI provider framework + mocks + metering**, CI |
| 2 | [PHASE_2_VOICE_TRANSLATION.md](docs/phases/PHASE_2_VOICE_TRANSLATION.md) | Audio capture, WS gateway, VAD, ASR/LangID/MT/TTS real adapters (kn/en/hi), term guard, confidence and warnings, corrections, replay, history, standalone translator UI, eval harness v1 |
| 3 | [PHASE_3_MEDICAL_SCRIBE.md](docs/phases/PHASE_3_MEDICAL_SCRIBE.md) | Consent capture, consultations and encounters, recording, transcript, LLM extraction with provenance, note editor, section regenerate, approve/reject, versioning, PDF, consultation workspace |
| 4 | [PHASE_4_PRESCRIPTION_DISCHARGE.md](docs/phases/PHASE_4_PRESCRIPTION_DISCHARGE.md) | Prescription dictation, medicine catalogue, allergy/dose/interaction validation, clarifications, signature, Rx PDF, discharge summary generator, templates, patient history summarizer + cited Q&A |
| 5 | [PHASE_5_EHR_INTEGRATION.md](docs/phases/PHASE_5_EHR_INTEGRATION.md) | Canonical model, connector SDK, FHIR R4 connector (+ SMART), REST connector, webhooks, HL7 v2 (MLLP), field mapping, outbox sync, retry, logs, dashboard, HAPI FHIR test EHR |
| 6 | [PHASE_6_ENTERPRISE_SAAS.md](docs/phases/PHASE_6_ENTERPRISE_SAAS.md) | Plans/subscriptions/usage limits, hospital admin and departments, MFA, data deletion workflows, retention admin, reports, white-label, security hardening, prod deployment runbook |

## Dependency graph

```
Phase 1 ──► Phase 2 (translator) ──► Phase 3 (scribe reuses audio pipeline + ASR)
                                        │
                                        ▼
                                     Phase 4 (Rx/discharge reuse extraction + doc lifecycle)
                                        │
                                        ▼
                                     Phase 5 (syncs approved docs from 3 & 4)
                                        │
                                        ▼
                                     Phase 6 (hardening across everything)
```

Phase 5's design work (canonical model, connector interface) can start during
Phase 4 because it only *consumes* approved documents.

## Definition of Done (every feature)

- [ ] Migration + model + schemas + repository + service + router, typed and lint-clean
- [ ] RBAC permission checks + tenant scoping + audit logging
- [ ] Unit + integration tests (happy path, validation failure, permission denied, cross-tenant denied)
- [ ] UI wired to the real API (no static placeholders for critical features), with loading/empty/error states
- [ ] E2E test for the user-facing workflow
- [ ] Docs updated (API, schema, ADR if needed), TASKS.md ticked, CHANGELOG entry
- [ ] No PHI in logs; synthetic data only in fixtures

## Phase report template

Write this at the end of every phase. Append it to `docs/phases/REPORTS.md` and summarize it to the user.

```markdown
## Phase N report: <name> (<date>)
1. Features completed:
2. Files created or modified (key paths):
3. Database changes (migrations, tables, indexes):
4. APIs implemented (method + path):
5. Tests executed and results (counts, coverage, failures):
6. External credentials required (and which features run on mocks until provided):
7. Outstanding issues / known limitations:
8. Recommended next development tasks:
```

## Risk register

| Risk | Impact | Mitigation |
|---|---|---|
| Kannada ASR accuracy on medical terms is poor | Unsafe translations | Per-language provider routing, eval harness, term guard, `[unclear]` markers, doctor correction |
| End-to-end translation latency too high for conversation | Poor UX | Streaming ASR where supported, parallel MT+TTS prefetch, latency budget in eval, fast TTS voices |
| LLM hallucinates clinical facts | Patient harm | Source-linked provenance, post-validation dropping unsourced items, `not_documented`, mandatory approval |
| Drug interaction data licensing | Feature gap | `DrugKnowledgeProvider` interface; explicit "unavailable" state until licensed source configured |
| EHRs differ widely | Integration delays | Capability discovery, per-connection field mapping, staged inbound data, HAPI test server |
| Regulatory requirements (DPDP, ABDM, CDSCO SaMD questions) | Launch blocker | Compliance assessment before production (see SECURITY.md § 8); no certification claims |
| Cross-tenant data leak | Severe | App-layer scoping + RLS + automated isolation tests in CI |
| Vendor lock-in / price change | Cost | Independent provider layer; metered cost per capability |

## Timeline guidance (indicative, 2–3 engineers)

| Phase | Effort |
|---|---|
| 1 Foundation | 3–4 weeks |
| 2 Translator | 4–5 weeks (incl. provider evaluation) |
| 3 Scribe | 4–5 weeks |
| 4 Rx + Discharge + History | 4–6 weeks |
| 5 EHR integration | 5–6 weeks |
| 6 Enterprise | 4–6 weeks + compliance work |

These are estimates to plan against, not commitments. Re-estimate at each phase report.
