# AI Clinical Copilot

A voice-first AI assistant for doctors, clinics and hospitals. It translates live
doctor–patient conversations across Indian languages (Kannada, Hindi, English and more), turns consultations
into structured clinical notes, drafts prescriptions and discharge summaries from voice,
and syncs doctor-approved documents to existing EHR/HMS systems. It also runs fully on
its own, with no EHR at all.

> **Where the code is:** this `main` branch holds the original planning documents. The working app (all six
> phases) is on the [`phase-6-enterprise`](https://github.com/Lokeshashwath/voicefirstclinic/tree/phase-6-enterprise) branch, and the links below point there.

> **Status:** Phases 1–6 are built (foundation, live translator, medical scribe, prescriptions and discharge,
> EHR integration, enterprise features) and running as a public demo with real AI. It is **not yet cleared for
> real patient data**: see [What is not done yet](#what-is-not-done-yet). Progress: [TASKS.md](https://github.com/Lokeshashwath/voicefirstclinic/blob/phase-6-enterprise/TASKS.md).

> **Clinical safety notice:** This software produces *drafts* for a licensed clinician
> to review. It does not diagnose, prescribe, or sign anything by itself. No
> regulatory certification is claimed. See [docs/CLINICAL_SAFETY.md](https://github.com/Lokeshashwath/voicefirstclinic/blob/phase-6-enterprise/docs/CLINICAL_SAFETY.md).

![A live consultation: the patient speaks Kannada, the doctor reads English; the doctor answers in English, the patient gets Kannada](docs/images/demo-conversation.png)

## Live demo

**https://clinic.wamigo.cloud**: a demo clinic with made-up patients, running real AI (Sarvam for speech and
translation, OpenAI for drafting). Anyone may sign in with these shared accounts:

| Role | Email | Password |
|---|---|---|
| Clinic admin + doctor | `admin@example.com` | `WamigoDemo2026` |
| Doctor (General Medicine) | `doctor@example.com` | `WamigoDemo2026` |
| Doctor (Paediatrics) | `paeds@example.com` | `WamigoDemo2026` |
| Nurse | `nurse@example.com` | `WamigoDemo2026` |
| Receptionist | `reception@example.com` | `WamigoDemo2026` |

**Try this:** sign in as `doctor@example.com` → **Patients** → *Meenakshi Demo* (speaks Kannada) → **Start
conversation** → *Translate live* → **Patient agrees** → **Start conversation**. Type or speak a few lines in each
language, then press **Finish & draft records** and open the draft note and prescription. Then try
**New prescription → Dictate by voice** on *Ramesh Sample*, and **Admissions → Admit patient → Start discharge
summary** on *Fatima Placeholder*.

- **Demo only. Never enter real patient data**, real names or real phone numbers. The accounts are shared with
  everyone who reads this page, and anything you type can be seen by the next visitor.
- Please don't change the shared passwords or turn on two-factor sign-in for these accounts.
- Email is not connected: invitations and password resets are not delivered.
- The demo has no licensed medicine catalogue or drug-interaction source loaded, so prescriptions say so and ask
  you to confirm each medicine. The demo may be reset at any time. Hosting: [DEPLOYMENT.md § 10](https://github.com/Lokeshashwath/voicefirstclinic/blob/phase-6-enterprise/DEPLOYMENT.md).

## How it works

**1. Start a conversation from the patient's record.** Choose *Translate live* (doctor and patient speak different
languages) or *Record only* (same language, recorded for the note). Set each side's language; the patient's language
can also be detected automatically.

<img src="docs/images/demo-start.png" alt="Start a conversation: translate live or record only, with the doctor's and patient's languages" width="560">

**2. Consent first.** The patient sees a consent notice in their own language. Nothing is recorded until they agree.

<img src="docs/images/demo-consent.png" alt="Patient consent notice in Kannada, with Patient agrees and Patient declines" width="560">

**3. Talk, each in your own language.** Each turn is transcribed, translated and spoken aloud in the other language.
The original words are always kept next to the translation. Safety checks run on every turn: medicine names and
doses are picked out, and a turn whose numbers differ from the original, or whose translation confidence is low, is
flagged for the doctor to confirm (see the screenshot at the top).

**4. Finish, and the AI drafts the records.** The clinical note and the prescription are drafted from the
conversation. Every item says where it came from (*patient-reported*, *doctor-observed*, *AI-drafted*…) and links
back to the transcript. Anything nobody said stays **Not documented**: the AI never fills a gap with a guess.

<img src="docs/images/demo-note.png" alt="Draft clinical note with provenance labels and Approve / Reject buttons" width="560">

**5. The doctor reviews and approves.** Nothing is final, signed or saved as a prescription until a doctor with the
right permission approves it. Unclear medicine names, strengths, doses, frequencies or durations come back as
questions, never as guesses. Approved documents get a PDF, are versioned, and can sync to the hospital's EHR.

<img src="docs/images/demo-prescription.png" alt="Draft prescription: drafted from the doctor's words, saved only when approved" width="560">

### Prescriptions by voice

From the patient's page, **New prescription** → **Dictate by voice** (or type). "Amlodipine 5 mg, one tablet once daily
in the morning after breakfast for 30 days" becomes a structured item: medicine, strength, amount, frequency, timing,
duration and quantity, with the doctor's own words kept beside it. Anything the doctor did not say comes back as a
question. "Give him paracetamol twice daily" asks for the strength, the amount per dose and the duration, and the item
cannot be verified until they are answered:

<img src="docs/images/demo-rx-questions.png" alt="A vague dictation becomes questions: no strength, no amount per dose, no duration; Verify stays disabled" width="560">

The doctor checks each item, verifies it and signs. Allergies on record are checked; drug interactions are reported
as *unavailable* until a licensed source is connected, never as "no interactions". The signed prescription is a
PDF with the doctor's signature, registration number and a content hash:
[sample prescription PDF](https://github.com/Lokeshashwath/voicefirstclinic/blob/phase-6-enterprise/docs/samples/demo-prescription.pdf).

<img src="docs/images/demo-rx-signed.png" alt="Signed prescription: Amlodipine 5 mg, 1 tablet once daily in the morning after food for 30 days, verified" width="560">

### Discharge summaries

From the patient's **Admissions** tab: admit the patient (ward, reason, admission diagnosis), then **Start discharge
summary** and dictate how the stay went. The AI drafts a 13-section summary. Patient, admission and discharge details,
dates and the doctor's registration come straight from the record; the AI writes only from the doctor's dictation,
and every line says which one it came from. A section with no source (here *History* and *Investigations*) stays
**Not documented**. The summary can be approved only after the discharge is recorded on the admission:
[sample discharge summary PDF](https://github.com/Lokeshashwath/voicefirstclinic/blob/phase-6-enterprise/docs/samples/demo-discharge-summary.pdf).

<img src="docs/images/demo-discharge.png" alt="Approved discharge summary: 13 sections, each line labelled Patient record, Admission record or Doctor's discharge dictation" width="460">

```mermaid
flowchart LR
  A[Doctor and patient speak] --> B[Speech to text]
  B --> C[Translation and safety checks]
  C --> D[Spoken aloud in the other language]
  C --> E[Transcript, originals kept]
  E --> F[AI drafts the note and prescription]
  F --> G{Doctor reviews}
  G -- edit or reject --> F
  G -- approve --> H[Signed record, PDF, EHR sync]
```

## What is built

| Phase | What it does |
|---|---|
| 1. Foundation | Sign-in, clinics as isolated tenants (PostgreSQL row-level security), staff invites and roles, patients with allergies, conditions and medicines, audit trail, the AI provider layer |
| 2. Live translator | 23 languages (11 with voice) through Sarvam AI; push-to-talk and hands-free modes; live captions; dose, number and medicine-name checks on every turn; corrections and replay |
| 3. Medical scribe | Consent-gated consultations; structured notes with provenance and click-to-source; immutable versions; approve, reject and amend; PDFs in all 23 languages |
| 4. Prescriptions and discharge | Dictation into structured prescription items with clarification questions; allergy checks; an approval gate enforced in the service and the database; discharge summaries; cited patient history |
| 5. EHR integration | FHIR R4, REST, signed webhooks and HL7 v2 (MLLP); an outbox with retries; record import and review; SMART on FHIR launch. Optional: the product runs fully standalone |
| 6. Enterprise | Plans and usage, departments and custom roles, two-factor sign-in, sessions, an audit viewer, DPDP data requests, white-label branding, a partner API |

Details per phase: [docs/phases/](https://github.com/Lokeshashwath/voicefirstclinic/tree/phase-6-enterprise/docs/phases/) and [docs/phases/REPORTS.md](https://github.com/Lokeshashwath/voicefirstclinic/blob/phase-6-enterprise/docs/phases/REPORTS.md).

## What is not done yet

From the [go-live checklist](https://github.com/Lokeshashwath/voicefirstclinic/blob/phase-6-enterprise/docs/compliance/GO_LIVE_CHECKLIST.md): a licensed medicine catalogue and drug-interaction
source, clinician review of the drafts, native-speaker review of the Kannada and Hindi text, an external
penetration test, a regulatory assessment and vendor agreements. Until then: **synthetic data only**.

## Operating modes (one product, one database)

| Mode | Who it's for | What it uses |
|---|---|---|
| **A. Standalone** | Individual doctors, small clinics with no EHR | Built-in patients, consultations, documents, PDFs |
| **B. EHR-integrated** | Hospitals with an EHR/HMS | FHIR R4, HL7 v2, REST, webhooks, SMART on FHIR |
| **C. Hybrid** | Hospitals connecting gradually | Pulls records from the EHR, works locally, syncs approved documents back |

All three modes run on the same core application and data model. An EHR connection is
an optional plug-in, never a dependency. See [ADR-0001](https://github.com/Lokeshashwath/voicefirstclinic/blob/phase-6-enterprise/docs/adr/0001-standalone-first-single-core.md).

## Key design principle: an independent AI provider layer

Speech recognition, language detection, translation, text-to-speech, LLM processing and
clinical extraction each sit behind **their own interface**, and each has its own
provider selection, routing per language, fallback and usage metering. You can swap
Kannada ASR from one vendor to another, or change the LLM, by editing configuration.
No application code changes. Today: Sarvam AI for speech, translation and voice; OpenAI or Anthropic Claude for
drafting. See [AI_PROVIDERS.md](https://github.com/Lokeshashwath/voicefirstclinic/blob/phase-6-enterprise/AI_PROVIDERS.md).

## Technology stack

| Layer | Choice |
|---|---|
| Frontend | Next.js (App Router), React, TypeScript (strict), Tailwind CSS, shadcn/ui, TanStack Query |
| Realtime | Browser media capture (WebRTC `getUserMedia` with echo cancellation and noise suppression) + WebSockets |
| Backend | Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2.x (async), Alembic |
| Data | PostgreSQL 16 (with row-level security), Redis 7 |
| Jobs | Celery (Redis broker) |
| Files | S3-compatible object storage (MinIO self-hosted), app-level envelope encryption |
| PDFs | fpdf2 + HarfBuzz shaping, Noto fonts (ADR-0010) |
| Infra | Docker, Docker Compose, Nginx, Ubuntu VPS, GitHub Actions |

## Documentation map

| Document | Purpose |
|---|---|
| [CLAUDE.md](https://github.com/Lokeshashwath/voicefirstclinic/blob/phase-6-enterprise/CLAUDE.md) | Rules for Claude Code (and humans) building this repo |
| [ARCHITECTURE.md](https://github.com/Lokeshashwath/voicefirstclinic/blob/phase-6-enterprise/ARCHITECTURE.md) | System architecture, module boundaries, data flows |
| [DEVELOPMENT_PLAN.md](https://github.com/Lokeshashwath/voicefirstclinic/blob/phase-6-enterprise/DEVELOPMENT_PLAN.md) | Phased roadmap, releases, acceptance criteria |
| [TASKS.md](https://github.com/Lokeshashwath/voicefirstclinic/blob/phase-6-enterprise/TASKS.md) | Live task checklist; update as work progresses |
| [AI_PROVIDERS.md](https://github.com/Lokeshashwath/voicefirstclinic/blob/phase-6-enterprise/AI_PROVIDERS.md) | Provider-independent AI layer: interfaces, routing, adapters, evaluation |
| [DATABASE_SCHEMA.md](https://github.com/Lokeshashwath/voicefirstclinic/blob/phase-6-enterprise/DATABASE_SCHEMA.md) | PostgreSQL schema, tenancy, retention |
| [API_DOCUMENTATION.md](https://github.com/Lokeshashwath/voicefirstclinic/blob/phase-6-enterprise/API_DOCUMENTATION.md) | REST + WebSocket API reference (`/api/v1`) |
| [SECURITY.md](https://github.com/Lokeshashwath/voicefirstclinic/blob/phase-6-enterprise/SECURITY.md) | Security, privacy, compliance (DPDP, ABDM) |
| [DEPLOYMENT.md](https://github.com/Lokeshashwath/voicefirstclinic/blob/phase-6-enterprise/DEPLOYMENT.md) | Ubuntu VPS deployment, backups, CI/CD, the demo server |
| [INTEGRATION_GUIDE.md](https://github.com/Lokeshashwath/voicefirstclinic/blob/phase-6-enterprise/INTEGRATION_GUIDE.md) | Universal EHR integration engine and connectors |
| [CHANGELOG.md](https://github.com/Lokeshashwath/voicefirstclinic/blob/phase-6-enterprise/CHANGELOG.md) | Release history |
| [docs/phases/](https://github.com/Lokeshashwath/voicefirstclinic/tree/phase-6-enterprise/docs/phases/) | One build file per phase, each with scope, tasks, tests, exit criteria |
| [docs/adr/](https://github.com/Lokeshashwath/voicefirstclinic/tree/phase-6-enterprise/docs/adr/) | Architecture Decision Records |
| [docs/CLINICAL_SAFETY.md](https://github.com/Lokeshashwath/voicefirstclinic/blob/phase-6-enterprise/docs/CLINICAL_SAFETY.md) | Clinical safety rules and how the code enforces them |
| [docs/TESTING.md](https://github.com/Lokeshashwath/voicefirstclinic/blob/phase-6-enterprise/docs/TESTING.md) | Test strategy, synthetic data, AI output validation |
| [docs/UI_GUIDE.md](https://github.com/Lokeshashwath/voicefirstclinic/blob/phase-6-enterprise/docs/UI_GUIDE.md) | Navigation, screens, consultation workspace, design tokens |

## Repository layout

```
voicefirstclinic/
├── apps/
│   ├── api/                 FastAPI backend (modular monolith)
│   └── web/                 Next.js frontend
├── infra/
│   ├── docker/              Dockerfiles
│   ├── nginx/               Nginx configs (dev + prod)
│   ├── litespeed/           Virtual host for the demo server
│   ├── compose/             docker-compose.yml, docker-compose.prod.yml, shared-host overlay, test EHR
│   └── scripts/             deploy, backup, restore, dev setup, demo seed
├── docs/                    ADRs, phase build files, guides, compliance
├── .github/workflows/       CI/CD
└── *.md                     Top-level documentation
```

Full module layout: [ARCHITECTURE.md § Repository structure](https://github.com/Lokeshashwath/voicefirstclinic/blob/phase-6-enterprise/ARCHITECTURE.md#4-repository-structure).

## Quick start

Requirements: Docker, plus (for local development) Python with [uv](https://docs.astral.sh/uv/) and Node 24 with pnpm.

```bash
infra/scripts/dev-setup.sh          # creates .env with generated secrets (never commit it)

# Option A: everything in containers
docker compose -f infra/compose/docker-compose.yml --env-file .env --profile app up -d --build
#   App:      http://localhost:8090      (Nginx → web + API on one origin)
#   API docs: http://localhost:8090/api/v1/docs
#   Mailpit:  http://localhost:8035      (verification and invite emails land here)

# Option B: infrastructure in containers, API and web running locally (hot reload)
docker compose -f infra/compose/docker-compose.yml --env-file .env up -d postgres redis mailpit minio
cd apps/api && uv sync && uv run alembic upgrade head && uv run uvicorn app.main:app --reload --port 8010
cd apps/web && pnpm install && pnpm dev   # http://localhost:3010 (proxies /api to :8010)

# Demo clinic with one account per role and synthetic patients (local stack only)
python infra/scripts/seed_demo.py       # admin@example.com, doctor@example.com, … password demo12345678
```

Host ports (127.0.0.1 only): Postgres 5442, Redis 6389, API 8010, web 3010, Nginx 8090,
Mailpit 8035/1035, MinIO 9010/9011. They avoid clashing with other local projects.

With no AI credentials set, the system uses **mock providers** that are clearly labelled
`DEVELOPMENT ONLY — NOT REAL AI` in the UI and in API responses. Production startup
refuses to boot with mock providers enabled.

### Tests

```bash
cd apps/api && uv run pytest            # unit, integration, security, AI contracts (needs postgres+redis)
cd apps/web && pnpm test                # component and validation tests
cd apps/web && pnpm e2e                 # Playwright end-to-end workflows (starts API + web)
```

## Data policy

- Use **synthetic patient data only** in development, testing and the public demo.
- Never commit credentials, `.env` files, audio, or patient data.
- Production deployment requires explicit approval (GitHub `production` environment with required reviewers).
