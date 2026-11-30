# AI Clinical Copilot

A voice-first AI assistant for doctors, clinics and hospitals. It translates live
doctor–patient conversations (Kannada ↔ English ↔ Hindi to start), turns consultations
into structured clinical notes, drafts prescriptions and discharge summaries from voice,
and syncs doctor-approved documents to existing EHR/HMS systems. It also runs fully on
its own, with no EHR at all.

> **Status:** Phase 1 (Foundation) and Phase 2 (standalone voice translator, Sarvam AI) are implemented on
> branches `phase-1-foundation` and `phase-2-translator`. The translator runs on development mocks until a
> `SARVAM_API_KEY` is configured. See [TASKS.md](TASKS.md) and [docs/phases/REPORTS.md](docs/phases/REPORTS.md).

> **Clinical safety notice:** This software produces *drafts* for a licensed clinician
> to review. It does not diagnose, prescribe, or sign anything by itself. No
> regulatory certification is claimed. See [docs/CLINICAL_SAFETY.md](docs/CLINICAL_SAFETY.md).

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

- **Demo only. Never enter real patient data**, real names or real phone numbers. The accounts are shared with
  everyone who reads this page, and anything you type can be seen by the next visitor.
- Please don't change the shared passwords or turn on two-factor sign-in for these accounts.
- Email is not connected: invitations and password resets are not delivered.
- The demo may be reset at any time. How it is hosted: [DEPLOYMENT.md § 10](DEPLOYMENT.md).

---

## Operating modes (one product, one database)

| Mode | Who it's for | What it uses |
|---|---|---|
| **A. Standalone** | Individual doctors, small clinics with no EHR | Built-in patients, consultations, documents, PDFs |
| **B. EHR-integrated** | Hospitals with an EHR/HMS | FHIR R4, HL7 v2, REST, webhooks, SMART on FHIR |
| **C. Hybrid** | Hospitals connecting gradually | Pulls records from the EHR, works locally, syncs approved documents back |

All three modes run on the same core application and data model. An EHR connection is
an optional plug-in, never a dependency. See [ADR-0001](docs/adr/0001-standalone-first-single-core.md).

## MVP priorities

| Priority | Capability | Phase |
|---|---|---|
| — | Foundation: auth, tenancy, patients, dashboard, **AI provider layer** | Phase 1 |
| **1** | Standalone voice translator: Kannada ↔ English ↔ Hindi, real ASR + TTS | Phase 2 |
| **2** | AI Medical Scribe: consent-gated recording, structured clinical notes | Phase 3 |
| **3** | Prescription + discharge summary generator: voice drafting, doctor approval | Phase 4 |
| **4** | EHR integration engine: FHIR + REST first, then HL7 v2 and other legacy connectors | Phase 5 |
| — | Enterprise SaaS: subscriptions, usage, hospital admin, hardening | Phase 6 |

## Key design principle: an independent AI provider layer

Speech recognition, language detection, translation, text-to-speech, LLM processing and
clinical extraction each sit behind **their own interface**, and each has its own
provider selection, routing per language, fallback and usage metering. You can swap
Kannada ASR from one vendor to another, or change the LLM, by editing configuration.
No application code changes. See [AI_PROVIDERS.md](AI_PROVIDERS.md).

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
| [CLAUDE.md](CLAUDE.md) | Rules for Claude Code (and humans) building this repo |
| [ARCHITECTURE.md](ARCHITECTURE.md) | System architecture, module boundaries, data flows |
| [DEVELOPMENT_PLAN.md](DEVELOPMENT_PLAN.md) | Phased roadmap, releases, acceptance criteria |
| [TASKS.md](TASKS.md) | Live task checklist; update as work progresses |
| [AI_PROVIDERS.md](AI_PROVIDERS.md) | Provider-independent AI layer: interfaces, routing, adapters, evaluation |
| [DATABASE_SCHEMA.md](DATABASE_SCHEMA.md) | PostgreSQL schema, tenancy, retention |
| [API_DOCUMENTATION.md](API_DOCUMENTATION.md) | REST + WebSocket API reference (`/api/v1`) |
| [SECURITY.md](SECURITY.md) | Security, privacy, compliance (DPDP, ABDM) |
| [DEPLOYMENT.md](DEPLOYMENT.md) | Ubuntu VPS deployment, backups, CI/CD |
| [INTEGRATION_GUIDE.md](INTEGRATION_GUIDE.md) | Universal EHR integration engine and connectors |
| [CHANGELOG.md](CHANGELOG.md) | Release history |
| [docs/phases/](docs/phases/) | One build file per phase, each with scope, tasks, tests, exit criteria |
| [docs/adr/](docs/adr/) | Architecture Decision Records |
| [docs/CLINICAL_SAFETY.md](docs/CLINICAL_SAFETY.md) | Clinical safety rules and how the code enforces them |
| [docs/TESTING.md](docs/TESTING.md) | Test strategy, synthetic data, AI output validation |
| [docs/UI_GUIDE.md](docs/UI_GUIDE.md) | Navigation, screens, consultation workspace, design tokens |

## Repository layout (target)

```
voicefirstclinic/
├── apps/
│   ├── api/                 FastAPI backend (modular monolith)
│   └── web/                 Next.js frontend
├── infra/
│   ├── docker/              Dockerfiles
│   ├── nginx/               Nginx configs (dev + prod)
│   ├── compose/             docker-compose.yml, docker-compose.prod.yml, test EHR
│   └── scripts/             backup.sh, restore.sh, bootstrap.sh
├── docs/                    ADRs, phase build files, guides
├── .github/workflows/       CI/CD
└── *.md                     Top-level documentation
```

Full module layout: [ARCHITECTURE.md § Repository structure](ARCHITECTURE.md#4-repository-structure).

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
```

Host ports (127.0.0.1 only): Postgres 5442, Redis 6389, API 8010, web 3010, Nginx 8090,
Mailpit 8035/1035, MinIO 9010/9011. They avoid clashing with other local projects.

With no AI credentials set, the system uses **mock providers** that are clearly labelled
`DEVELOPMENT ONLY — NOT REAL AI` in the UI and in API responses. Production startup
refuses to boot with mock providers enabled.

### Tests

```bash
cd apps/api && uv run pytest            # 80 tests: unit, integration, security, AI contracts (needs postgres+redis)
cd apps/web && pnpm test                # component and validation tests
cd apps/web && pnpm e2e                 # Playwright: register → verify → login → patients (starts API + web)
```

## Data policy

- Use **synthetic patient data only** in development and testing.
- Never commit credentials, `.env` files, audio, or patient data.
- Production deployment requires explicit approval (GitHub `production` environment with required reviewers).
