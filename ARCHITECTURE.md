# Architecture: AI Clinical Copilot

## 1. Goals and constraints

| Goal | Architectural consequence |
|---|---|
| Works with **no EHR** (standalone-first) | The platform owns a complete clinical data model. EHR connectors are optional adapters at the edge. |
| Same product for standalone, integrated and hybrid | One codebase and one schema. "Mode" is a per-organization configuration, not a fork. |
| Swap AI vendors per capability | Six independent provider interfaces with per-capability, per-language routing |
| Clinical safety | Draft → review → approve lifecycle, provenance on every AI item, immutable versions |
| Multi-tenant SaaS | `organization_id` everywhere, repository-level scoping + PostgreSQL RLS |
| Small team, VPS deployment | Modular monolith (one API service + workers), Docker Compose, no Kubernetes needed for MVP |
| Privacy (DPDP, ABDM-aligned) | Consent records, audit logs, encrypted object storage, configurable retention |

## 2. System context

```
                ┌───────────────────────────────────────────────────────────┐
 Doctor/Nurse/  │                     AI Clinical Copilot                   │
 Receptionist ──┼─► Web app (Next.js) ──HTTPS/WSS──► Nginx ──► API (FastAPI)│
 (browser,      │                                         │       │         │
  tablet)       │                                         │       ├─► PostgreSQL
                │                                         │       ├─► Redis (cache, rate limit, pub/sub, broker)
                │                                         │       ├─► Object storage (MinIO / S3), encrypted
                │                                         │       └─► Celery workers (AI jobs, PDFs, sync, retention)
                └─────────────────────────────────────────┼─────────────────┘
                                                          │
          ┌───────────────────────────────┬───────────────┴──────────────┐
          ▼                               ▼                              ▼
   AI providers (per capability)    Hospital EHR / HMS             Email (SMTP adapter)
   ASR · LangID · MT · TTS · LLM    FHIR R4 · HL7 v2 · REST ·
   (vendor APIs or self-hosted)     Webhooks · SMART on FHIR
```

## 3. Architectural style: modular monolith

A single FastAPI application is split into **domain modules** with explicit boundaries.
Background work runs in Celery workers built from the same image. This gives us
transactional consistency for clinical records and simple deployment. Module boundaries
stay clean enough to extract a service later (likely candidates: realtime voice gateway,
integration engine). See [ADR-0002](docs/adr/0002-modular-monolith.md).

### 3.1 Module map

```
                 ┌──────────────────────── Core platform ────────────────────────┐
                 │ auth · organizations · users/roles/permissions · tenancy ·    │
                 │ audit · consent · storage · pdf · notifications · settings    │
                 └───────────────────────────────────────────────────────────────┘
                        ▲                 ▲                        ▲
┌───────────────┐  ┌────┴──────────┐  ┌───┴────────────┐  ┌────────┴────────┐
│ Patients      │  │ Consultations │  │ Clinical docs  │  │ Integration     │
│ profile,      │◄─┤ encounters,   │◄─┤ scribe notes,  │──►│ engine (EHR)    │
│ allergies,    │  │ audio session,│  │ prescriptions, │  │ connectors,     │
│ meds, history │  │ transcripts   │  │ discharge,     │  │ mapping, sync   │
└───────────────┘  └──────┬────────┘  │ documents      │  └─────────────────┘
                          │           └───────┬────────┘
                   ┌──────┴────────┐          │
                   │ Translation   │   ┌──────┴────────┐
                   │ (standalone-  │   │ History       │
                   │  capable)     │   │ summarizer/QA │
                   └──────┬────────┘   └──────┬────────┘
                          ▼                   ▼
                 ┌─────────────────────────────────────────┐
                 │ AI provider layer (independent adapters) │
                 │ ASR · LangID · MT · TTS · LLM · Extract  │
                 └─────────────────────────────────────────┘
                 ┌─────────────────────────────────────────┐
                 │ Subscriptions & usage (Phase 6)          │
                 └─────────────────────────────────────────┘
```

**Dependency rules** (enforced in CI by `import-linter` contracts):
- `ai/` depends on nothing in `modules/`. Modules depend on `ai/interfaces` only, never on `ai/adapters`.
- `integrations/` depends on the **canonical model** and module *services*. It never writes tables directly.
- `translation` must not depend on `patients` or `integrations`, because standalone translation works without a patient.
- Clinical document modules depend on `patients` and `consultations`. Never the reverse.

## 4. Repository structure

```
voicefirstclinic/
├── apps/
│   ├── api/
│   │   ├── pyproject.toml, uv.lock, alembic.ini
│   │   ├── app/
│   │   │   ├── main.py                 app factory, middleware, router mounting
│   │   │   ├── core/
│   │   │   │   ├── config.py           pydantic-settings; per-env validation
│   │   │   │   ├── db.py               async engine, session, RLS session hook
│   │   │   │   ├── tenancy.py          TenantContext, tenant-scoped repository base
│   │   │   │   ├── security.py         password hashing (argon2id), JWT, CSRF
│   │   │   │   ├── permissions.py      RBAC permission registry + dependency
│   │   │   │   ├── errors.py           problem+json handlers
│   │   │   │   ├── logging.py          structlog config, PHI redaction filter
│   │   │   │   ├── rate_limit.py       Redis sliding-window limiter
│   │   │   │   └── crypto.py           envelope encryption (AES-256-GCM)
│   │   │   ├── modules/
│   │   │   │   ├── auth/ organizations/ users/ patients/ encounters/
│   │   │   │   ├── consultations/ translation/ scribe/ prescriptions/
│   │   │   │   ├── medicines/ discharge/ history/ documents/ consent/
│   │   │   │   ├── audit/ reports/ dashboard/ billing/ settings/
│   │   │   │   └── <module>/ {models,schemas,repository,service,router,tasks,permissions}.py
│   │   │   ├── ai/
│   │   │   │   ├── interfaces/         asr.py langid.py translation.py tts.py llm.py extraction.py
│   │   │   │   ├── adapters/           mock/ anthropic/ google/ azure/ sarvam/ ai4bharat/ openai/ ...
│   │   │   │   ├── registry.py         capability → adapter resolution from config
│   │   │   │   ├── routing.py          per-language / per-task routing + fallback chains
│   │   │   │   ├── metering.py         ai_usage_records, latency, cost estimates
│   │   │   │   ├── safety/             medical-term guard, numeric consistency, confidence scoring
│   │   │   │   ├── prompts/            versioned prompt templates + JSON schemas
│   │   │   │   └── eval/               offline evaluation harness + golden sets (synthetic)
│   │   │   ├── integrations/
│   │   │   │   ├── canonical/          internal clinical data model (pydantic)
│   │   │   │   ├── connectors/         base.py fhir_r4/ hl7v2/ rest/ webhook/ custom/
│   │   │   │   ├── mapping/            field-mapping engine + validators
│   │   │   │   └── sync/               outbox, job runner, retry, idempotency, logs
│   │   │   ├── realtime/               WebSocket gateway for voice sessions
│   │   │   ├── storage/                object storage client + encryption + retention
│   │   │   ├── pdf/                    fpdf2 + HarfBuzz renderer, bundled Noto fonts
│   │   │   └── workers/                celery_app.py, beat schedule
│   │   ├── migrations/                 Alembic
│   │   └── tests/                      unit/ integration/ security/ ai_validation/ fixtures/
│   └── web/
│       ├── package.json, tsconfig.json (strict), next.config.ts, tailwind.config.ts
│       ├── src/app/                    App Router routes (see docs/UI_GUIDE.md)
│       ├── src/components/             ui/ (shadcn) + domain components
│       ├── src/features/               translator/ scribe/ prescriptions/ discharge/ ...
│       ├── src/lib/api/                generated OpenAPI client + query hooks
│       ├── src/lib/audio/              capture, AudioWorklet PCM encoder, playback queue
│       ├── src/lib/ws/                 typed WebSocket client with reconnect
│       └── tests/ + e2e/               Vitest + Playwright
├── infra/
│   ├── docker/                         api.Dockerfile web.Dockerfile
│   ├── nginx/                          nginx.dev.conf nginx.prod.conf
│   ├── compose/                        docker-compose.yml docker-compose.prod.yml docker-compose.test-ehr.yml
│   └── scripts/                        backup.sh restore.sh bootstrap-vps.sh
├── docs/  (adr/, phases/, CLINICAL_SAFETY.md, TESTING.md, UI_GUIDE.md)
└── .github/workflows/                  ci.yml deploy.yml
```

## 5. Key runtime flows

### 5.1 Live two-way translation (Phase 2)

Turn-based streaming over WebSocket. Media capture uses WebRTC browser APIs, but there
is no peer-to-peer media path: both participants are in the same room, around one device.
See [ADR-0008](docs/adr/0008-realtime-voice-transport.md).

```
Browser                               API realtime gateway                AI layer
───────                               ────────────────────                ────────
getUserMedia({echoCancellation,
  noiseSuppression, autoGainControl,
  deviceId})
AudioWorklet → PCM16 16 kHz mono
  20–40 ms frames ──── WS binary ───► buffer per turn + VAD/endpointing
[Doctor speaks] / [Patient speaks]    (speaker = UI turn button, or
  buttons set active speaker           provider diarization when enabled)
                                      on end-of-utterance:
                                        ├─ LanguageID (if auto) ───────► langid.detect()
                                        ├─ ASR ────────────────────────► asr.transcribe(lang)
                                        │    ◄── text + word confidences
                                        ├─ Medical-term guard: protect drug names,
                                        │   numbers, units with placeholders
                                        ├─ MT ─────────────────────────► translation.translate()
                                        ├─ Restore protected terms; numeric/unit
                                        │   consistency check; back-translation QE
                                        ├─ Confidence = f(ASR, MT-QE, guard checks)
   ◄── WS json: transcript.partial / transcript.final / translation.final{confidence, warnings}
                                        └─ TTS ────────────────────────► tts.synthesize(target_lang)
   ◄── WS binary/URL: audio for playback (replayable; cached short-term)
Doctor can edit a translation ─ REST PATCH ─► stored as correction (original kept)
```

Persistence: `translation_sessions`, `transcripts` (segments), `translations`, and
`audio_sessions` metadata. Audio goes to object storage **only if consent allows
retention**. Otherwise it is processed in memory and discarded.

### 5.2 Medical scribe (Phase 3)

```
Consent captured ─► Consultation started ─► audio stream ─► ASR segments (+ translation if bilingual)
  ─► transcript finalized ─► Celery: scribe.generate
       ├─ LLM extraction with strict JSON schema (structured output)
       ├─ each item: {value, provenance, source_segment_ids, confidence}
       ├─ validator: reject items with no source segments (except ai_suggestion, labelled)
       ├─ missing sections → "not_documented"
       └─ save clinical_notes (status=draft, version=1) + document version snapshot
  ─► Doctor reviews/edits/regenerates section ─► approve (re-auth if org policy) ─► immutable version
  ─► PDF render ─► medical_documents ─► (optional) outbox → EHR sync
```

### 5.3 Prescription dictation (Phase 4)

```
Dictation audio ─► ASR ─► LLM parse to prescription_items (strict schema)
  ─► medicine catalogue match (generic/brand) ─► validation:
       allergy check (patient_allergies) · dose range · interaction check (licensed source adapter)
       · ambiguity detector (missing strength/frequency/duration, homophones, low ASR confidence)
  ─► clarification requests shown inline; cannot approve while any open clarification remains
  ─► doctor verifies each item ─► sign (doctor signature asset) ─► PDF
```

### 5.4 Approval-controlled EHR synchronization (Phase 5)

Transactional outbox: approving a document writes the approval **and** a
`synchronization_jobs` row in one DB transaction. A worker delivers it to the connector.
EHR downtime never blocks clinical work. See [ADR-0007](docs/adr/0007-ehr-canonical-model-and-outbox.md).

```
approve(document) ──TX──► document.status=approved + synchronization_jobs(pending, idempotency_key)
worker ─► connector.capabilities() ─► map canonical → target (FHIR Composition/DocumentReference/...)
       ─► send with idempotency (FHIR conditional create on identifier / client-generated ID)
       ─► success: job=succeeded, external_id stored
       ─► transient failure: retry w/ exponential backoff + jitter (max N), then failed + alert
       ─► permanent failure (4xx validation): failed_permanent, surfaced in Integrations dashboard
Inbound data ─► validate ─► staged as external records (read-only, source-labelled)
             ─► merge into local clinical record only with authorized user action or explicit mapping rule
```

## 6. Multi-tenancy

- **Tenant = organization.** Users belong to one organization (a super admin can span them). Departments sit inside it.
- Every tenant-scoped table has `organization_id NOT NULL` and indexes that lead with it.
- **Layer 1, application:** `TenantContext` is resolved from the JWT and injected into
  repositories. The tenant-scoped base repository always adds `WHERE organization_id = :org`.
- **Layer 2, database:** PostgreSQL row-level security on every tenant table, with the policy
  `organization_id = current_setting('app.current_org_id')::uuid`. The API sets this per
  transaction (`SET LOCAL`). The app DB role is not the table owner and has no `BYPASSRLS`.
- **Layer 3, object storage:** keys are prefixed `org/{organization_id}/...`. Access always goes through the API using short-lived signed URLs.
- Tenant isolation tests run in CI (see [docs/TESTING.md](docs/TESTING.md)).

See [ADR-0004](docs/adr/0004-multitenancy-rls.md).

## 7. Clinical document lifecycle

```
           generate/regenerate              approve (doctor, permission-checked)
 (none) ───────────────────────► draft ───────────────────────────────► approved ──► (synced)
                                   │ ▲ edit (new draft version)              │
                                   │ └──────────┘                            │ amend
                                   ├─ reject ─► rejected                     ▼
                                   └─ (prescriptions) open clarifications block approval   amended → new draft linked to prior approved version
```

- Every save creates a row in `clinical_document_versions` (immutable JSON snapshot + SHA-256 + author + AI/human origin).
- Approved versions are immutable. Corrections create an amendment.
- AI-generated content is marked at item level (`provenance=ai_suggestion` or `ai_generated=true`).
  The PDF shows an "AI-assisted draft, reviewed and approved by Dr X on <date>" footer.

See [ADR-0006](docs/adr/0006-approval-gated-document-lifecycle.md).

## 8. AI provider layer (summary)

Six independent interfaces: `ASRProvider`, `LanguageIdProvider`, `TranslationProvider`,
`TTSProvider`, `LLMProvider`, `ClinicalExtractionProvider`. Each one is resolved from
configuration per capability, per language, and optionally per organization, with fallback
chains and usage metering. Full specification: [AI_PROVIDERS.md](AI_PROVIDERS.md) and [ADR-0003](docs/adr/0003-independent-ai-provider-layer.md).

## 9. Cross-cutting concerns

| Concern | Approach |
|---|---|
| AuthN | Email + password (argon2id); short-lived JWT access token (15 min, in memory); rotating refresh token in an `HttpOnly; Secure; SameSite=Strict` cookie; server-side session table; TOTP MFA (Phase 6). See [ADR-0011](docs/adr/0011-authentication-sessions.md). |
| AuthZ | RBAC: roles → permissions (e.g. `patient:read`, `note:approve`, `rx:sign`, `integration:manage`). Checked in router dependencies and again in services for sensitive actions. |
| Audit | `audit_logs` is append-only (DB grants deny UPDATE/DELETE to the app role). It records actor, action, resource, patient, IP, user agent and request ID. |
| Consent | `consent_records` per patient per purpose (`audio_recording`, `audio_retention`, `ai_processing`, `ehr_sharing`). Checked before recording starts. |
| Background jobs | Celery queues: `ai` (scribe/extraction), `pdf`, `sync`, `maintenance` (retention purge, cleanup). Beat runs schedules. See [ADR-0009](docs/adr/0009-background-jobs-celery.md). |
| Realtime | FastAPI WebSocket endpoint with per-session auth (short-lived WS ticket) and Redis pub/sub for multi-worker fan-out. |
| Observability | structlog JSON logs (PHI-redacted), `/health/live` and `/health/ready`, Prometheus metrics (`/metrics`, internal only), AI latency/cost metrics. |
| Config | pydantic-settings. `APP_ENV` = `development`, `test`, `staging` or `production`. Production validation refuses mock AI, debug mode, default secrets and HTTP origins. |
| PDFs | fpdf2 with HarfBuzz text shaping and bundled Noto fonts for all supported scripts (layouts in code). See [ADR-0010](docs/adr/0010-pdf-generation.md), amended in Phase 3. |
| i18n (UI) | UI strings in English first, with an i18n framework (`next-intl`) wired from Phase 1 so Kannada and Hindi UI can be added. |

## 10. Operating mode configuration

`organizations.operating_mode` ∈ `standalone | integrated | hybrid` drives UI and
behaviour. It never changes the data model:

| Behaviour | standalone | hybrid | integrated |
|---|---|---|---|
| Local patient registration | ✅ | ✅ | optional (may be disabled by policy) |
| Patient search includes EHR lookup | — | ✅ | ✅ |
| Approved docs auto-queued for sync | — | per document type | ✅ |
| EHR Integrations menu | hidden | ✅ | ✅ |
| Works if EHR is down | ✅ | ✅ (sync queued) | ✅ (sync queued) |

## 11. Architecture Decision Records

| ADR | Decision |
|---|---|
| [0001](docs/adr/0001-standalone-first-single-core.md) | Standalone-first, one core for all three modes |
| [0002](docs/adr/0002-modular-monolith.md) | Modular monolith: FastAPI + Next.js |
| [0003](docs/adr/0003-independent-ai-provider-layer.md) | Independent provider interface per AI capability |
| [0004](docs/adr/0004-multitenancy-rls.md) | Multi-tenancy via `organization_id` + PostgreSQL RLS |
| [0005](docs/adr/0005-audio-storage-and-retention.md) | Audio is consent-gated, stored separately, ephemeral by default |
| [0006](docs/adr/0006-approval-gated-document-lifecycle.md) | Approval-gated, versioned clinical documents |
| [0007](docs/adr/0007-ehr-canonical-model-and-outbox.md) | Canonical clinical model + connector plug-ins + transactional outbox |
| [0008](docs/adr/0008-realtime-voice-transport.md) | Realtime voice: WebRTC capture + WebSocket transport, turn-based |
| [0009](docs/adr/0009-background-jobs-celery.md) | Celery + Redis for background work |
| [0010](docs/adr/0010-pdf-generation.md) | Clinical PDFs (amended: fpdf2 + HarfBuzz instead of WeasyPrint) |
| [0011](docs/adr/0011-authentication-sessions.md) | JWT access + rotating refresh cookie, server-side sessions |
| [0012](docs/adr/0012-object-storage-encryption.md) | S3-compatible storage with app-level envelope encryption |
| [0013](docs/adr/0013-sarvam-ai-voice-and-translation.md) | Sarvam AI for speech, translation and voices (Phase 2), plus data-handling actions |
| [0014](docs/adr/0014-medicine-catalogue-data-source.md) | Medicine catalogue data source (proposed: owner to choose a licensed source) |
| [0015](docs/adr/0015-anthropic-claude-llm-for-scribe.md) | Anthropic Claude as the scribe LLM (Phase 3), plus data-handling actions |
