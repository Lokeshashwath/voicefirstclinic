# CLAUDE.md: Working Rules for This Repository

This file tells Claude Code (and any engineer) how to build the AI Clinical Copilot.
Read it at the start of every session, together with [TASKS.md](TASKS.md) and the
build file for the current phase in [docs/phases/](docs/phases/).

## 1. How to work

1. **Find the current phase.** Open [TASKS.md](TASKS.md) and take the first unchecked phase.
   Then read its build file `docs/phases/PHASE_N_*.md` end to end before writing code.
2. **Inspect before changing.** Read the existing code for the module you are about to
   touch. Preserve working functionality. Do not rewrite a module you have not read.
3. **Build vertical slices.** Do each feature as migration → model → repository → service →
   router → tests → UI → E2E test. Run the tests after every module. Fix failures
   before moving on.
4. **Update the docs as you go.** If you add an endpoint, update [API_DOCUMENTATION.md](API_DOCUMENTATION.md).
   A new table goes in [DATABASE_SCHEMA.md](DATABASE_SCHEMA.md). An architectural
   choice gets a new ADR in [docs/adr/](docs/adr/). Tick items in [TASKS.md](TASKS.md) and add
   to [CHANGELOG.md](CHANGELOG.md) under `Unreleased`.
5. **End every phase with the phase report** (template in [DEVELOPMENT_PLAN.md § Phase report](DEVELOPMENT_PLAN.md#phase-report-template)).
6. **Do not start the next phase** until the current phase's exit criteria pass.

## 2. Hard rules (never break these)

### Clinical safety
- AI never diagnoses, finalizes a prescription, or signs a document. Every clinical
  document is a `draft` until a doctor with the right permission approves it.
- Never invent clinical facts. A field with no source in the transcript or record is
  `not_documented`. It is never filled with a plausible guess.
- Every AI-produced item carries `provenance` (`patient_reported`, `doctor_observed`,
  `doctor_confirmed`, `ai_suggestion`) and links back to its source transcript segments.
- Ambiguous medicine names, strengths, doses, frequencies or durations raise a
  **clarification request**. They are never resolved by guessing.
- Uncertain translations are flagged in the UI. Original transcripts are always kept and viewable.
- See [docs/CLINICAL_SAFETY.md](docs/CLINICAL_SAFETY.md) for the enforcement checklist.

### AI providers
- Application code calls **only** the interfaces in `apps/api/app/ai/interfaces/`.
  It never imports a vendor SDK directly. Vendor SDKs live only in `apps/api/app/ai/adapters/<vendor>/`.
- Each capability (ASR, language ID, translation, TTS, LLM, clinical extraction) is
  configured on its own. Do not couple them. See [AI_PROVIDERS.md](AI_PROVIDERS.md).
- Mock providers are for development only. They return `is_mock: true`. The UI shows a
  visible "DEVELOPMENT ONLY — NOT REAL AI" banner, and `APP_ENV=production` refuses to
  start if any capability resolves to a mock. Never present mock output as real.
- API keys come from environment variables only. Never hardcode or log them.

### Data and security
- Every tenant-scoped table has `organization_id`. Every query goes through the tenant-scoped
  repository layer, and PostgreSQL RLS is the second line of defence. Never bypass either.
- Use synthetic data only. Never add real patient data, real names from records, or real
  audio to the repo, fixtures, logs or test output.
- Never log PHI (names, phone numbers, transcripts, note content). Log IDs.
- Write an audit log entry for every read or write of clinical data.
- Audio is consent-gated and short-lived by default. Never keep it indefinitely.

### Operations
- No destructive database operations (drop, truncate, destructive migrations on
  existing data, `docker volume rm`) without explicit user approval.
- No production deployment without explicit user approval.
- No commits of `.env`, credentials, keys, certificates, audio or patient data.
- Git: commit or push only when the user asks. Branch off `main` first.

## 3. Coding standards

### Backend (`apps/api`)
- Python 3.12, type hints everywhere, `mypy --strict` clean, `ruff` lint + format.
- Dependencies managed with `uv` (`pyproject.toml` + `uv.lock`).
- Module layout per domain: `models.py`, `schemas.py`, `repository.py`, `service.py`,
  `router.py`, `tasks.py`, `permissions.py`. Business logic lives in `service.py` only.
- Routers are thin. They validate, authorize, call the service, and return.
- Errors use RFC 9457 problem details (`application/problem+json`). Never leak stack
  traces, SQL, or provider error bodies to clients.
- Structured JSON logging via `structlog`, with a `request_id` and `organization_id` on every line.
- Async SQLAlchemy 2.x. Alembic migrations are reviewed by hand and never auto-applied to prod without CI.

### Frontend (`apps/web`)
- TypeScript `strict: true`, `noUncheckedIndexedAccess: true`. No `any` without a comment explaining why.
- Next.js App Router, shadcn/ui components, Tailwind tokens from [docs/UI_GUIDE.md](docs/UI_GUIDE.md).
- Server state through TanStack Query, with the API client generated from OpenAPI (`pnpm gen:api`).
  Never hand-write request types that the OpenAPI schema already defines.
- Forms use react-hook-form + zod.
- Every interactive control is keyboard accessible and labelled. The recording state is always visible.

### Tests
- Backend: `pytest` (unit, integration against real Postgres, security, AI output validation).
- Frontend: Vitest + Testing Library. E2E: Playwright.
- A feature is not done until its tests pass in CI. See [docs/TESTING.md](docs/TESTING.md).

## 4. Common commands

```bash
# Infrastructure (dev): Postgres 5442, Redis 6389, Mailpit 8035/1035, MinIO 9010
docker compose -f infra/compose/docker-compose.yml --env-file .env up -d postgres redis mailpit minio
# Full stack in containers (Nginx on http://localhost:8090)
docker compose -f infra/compose/docker-compose.yml --env-file .env --profile app up -d --build

# Backend (apps/api)
uv sync && uv run pytest -q
uv run alembic upgrade head
uv run python -m app.modules.medicines.seed --dev-sample  # global medicine catalogue (unverified dev sample; refused in production)
uv run alembic revision --autogenerate -m "<message>"   # then review by hand; add RLS/grants via migrations/helpers.py
uv run alembic check                                       # models and migrations must not drift
uv run ruff check . && uv run ruff format --check . && uv run mypy app && uv run lint-imports
uv run uvicorn app.main:app --reload --port 8010
uv run python -m app.integrations.hl7_listener --connection <id> --organization <id> --port 2575  # HL7 ADT in
# Test EHR (synthetic): HAPI FHIR on 8096, mock hospital REST API on 8097 (HAPI needs ~1.5 GB of memory)
docker compose -f infra/compose/docker-compose.test-ehr.yml up -d && python infra/scripts/seed_test_ehr.py

# Frontend (apps/web)
pnpm install && pnpm dev              # http://localhost:3010, proxies /api/* to 127.0.0.1:8010
pnpm lint && pnpm typecheck && pnpm test && pnpm build
pnpm e2e                              # Playwright; starts the API and the web dev server itself
# Regenerate the typed API client after any backend API change:
(cd ../api && uv run python -c "import json; from app.main import app; open('openapi.json','w',encoding='utf-8').write(json.dumps(app.openapi(), indent=1, ensure_ascii=False))")
pnpm gen:api
```

### Environment gotchas (learned in Phase 1)
- **Use `127.0.0.1`, not `localhost`,** for local service URLs on this Windows machine. `localhost` tries IPv6 first
  and the containers bind IPv4 only, which adds about 2 seconds to every new connection.
- **Next.js 16 differs from older versions.** Read `apps/web/node_modules/next/dist/docs/` before using a Next
  API (see `apps/web/AGENTS.md`). Cache Components is on: components that read URL data (`useSearchParams`,
  `usePathname`, `useParams`) must render inside `<Suspense>`.
- **shadcn/ui here is the Base UI variant** (`@base-ui/react`, not Radix). Check the generated component's props
  before use. Forms use the native `NativeSelect` for react-hook-form compatibility.
- If `next build` fails on `/_global-error` with "Cannot read properties of null (reading 'useContext')", check
  for duplicate `next@*` folders in `node_modules/.pnpm` and reinstall `node_modules` from the lockfile.
- **WebSockets in local dev:** the Next dev server does not proxy WebSockets. Set `NEXT_PUBLIC_WS_ORIGIN=ws://127.0.0.1:8010`
  (the Playwright config does this) and include the web origin in `ALLOWED_ORIGINS`. Through Nginx (port 8090) no
  override is needed.
- **Microphone capture:** the AudioWorklet must be connected to the destination (through a muted gain node), or Chrome
  never calls `process()` and no frames are produced.
- On Windows, run Python one-off scripts with `python` (not `python3`) and `PYTHONIOENCODING=utf-8` so Kannada and
  Hindi text prints correctly.

## 5. When credentials are missing

If a real provider key is not configured, say so in the phase report under "External
credentials required". Keep the mock adapter wired so the workflow still runs end to end
in development. Do not claim a workflow "works" in production terms when it has only run
against mocks.
