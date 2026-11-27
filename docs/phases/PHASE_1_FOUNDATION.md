# Phase 1: Foundation

**Release:** `v0.1.0` · **Prerequisite:** none · **Next:** [Phase 2: Voice Translation](PHASE_2_VOICE_TRANSLATION.md)

## Goal

A working, deployable skeleton. A doctor registers, verifies their email, logs in, manages
patients and sees a dashboard. Tenancy, RBAC and audit work and are tested. The **AI
provider framework** exists with mock adapters, routing, a production guard and usage metering,
so Phase 2 only has to add real adapters.

Keep it lean. Build only what Phases 2–3 need. Departments, subscriptions and MFA wait for Phase 6.

## Scope

**In:** monorepo, Docker dev stack, FastAPI app factory, config, logging, errors, DB +
Alembic + RLS, auth (register, verify, login, refresh, logout, forgot/reset), organizations,
users and staff invites, roles and permissions, audit logs, patients (CRUD, search, duplicates,
allergies, conditions, medications, timeline v0), dashboard v0, AI provider framework + mocks +
metering, `/ai/capabilities`, Next.js app shell with navigation, CI.

**Out:** real AI vendors (Phase 2), consultations (Phase 3), departments, billing, MFA (Phase 6).

## Work breakdown (do in order; run tests after each step)

### 1.1 Repository and tooling
- [ ] Monorepo layout per ARCHITECTURE.md § 4. `.gitignore` (env, keys, audio, eval reports, node_modules, .venv), `.editorconfig`, `.env.example`.
- [ ] `apps/api`: `uv init`, deps: fastapi, uvicorn[standard], gunicorn, pydantic-settings, sqlalchemy[asyncio], asyncpg, psycopg, alembic, argon2-cffi, pyjwt[crypto], structlog, redis, celery, httpx, cryptography, python-multipart, email-validator, weasyprint (Phase 3, can wait). Dev: pytest, pytest-asyncio, pytest-cov, httpx, faker, ruff, mypy, import-linter, bandit.
- [ ] `apps/web`: Next.js (App Router, TS strict, `noUncheckedIndexedAccess`), Tailwind, shadcn/ui init, TanStack Query, react-hook-form, zod, next-intl, openapi-typescript + openapi-fetch, Vitest + Testing Library, Playwright, ESLint.
- [ ] `infra/compose/docker-compose.yml`: postgres, redis, minio (+ bucket init), mailpit, api (reload), worker, web (dev), nginx (dev proxy so web and api share an origin).
- [ ] `infra/docker/api.Dockerfile`, `web.Dockerfile` (multi-stage, non-root).
- [ ] `.github/workflows/ci.yml` (api, web, security jobs; e2e job added at 1.9).

### 1.2 Backend core
- [ ] `core/config.py`: typed settings and per-environment validation (production rejects defaults, mocks, debug, wildcard CORS).
- [ ] `core/logging.py`: structlog JSON, request ID middleware, PHI redaction processor (deny-list of keys such as `name`, `phone`, `text`, `transcript`, `content`).
- [ ] `core/errors.py`: problem+json handlers. Generic 500.
- [ ] `core/db.py`: async engine, session dependency that runs `SET LOCAL app.current_org_id`.
- [ ] `core/tenancy.py`: `TenantContext`, `TenantScopedRepository[T]` base.
- [ ] `core/security.py`: argon2id, JWT issue/verify (EdDSA), refresh token hashing, CSRF double-submit.
- [ ] `core/permissions.py`: permission registry, `require(permission)` dependency.
- [ ] `core/rate_limit.py`: Redis sliding window dependency.
- [ ] `core/crypto.py`: envelope encryption + blind index HMAC helpers (needed for patient phone/email).
- [ ] Health endpoints.

### 1.3 Database
- [ ] Alembic setup (owner role for migrations). Migration helper `enable_rls(table)`.
- [ ] Phase 1 tables per DATABASE_SCHEMA.md § 7, including monthly partitions for `audit_logs` and `ai_usage_records`, plus a maintenance task that creates future partitions.
- [ ] Seed migration: permissions and system roles with their permission sets.
- [ ] DB roles: `app_owner`, `app_user` (grants; no UPDATE/DELETE on `audit_logs`).

### 1.4 Auth and organizations
- [ ] Register → creates organization (type `individual` or `clinic`, mode `standalone`) + user + doctor profile + `org_admin` and `doctor` roles → verification email (Mailpit in dev).
- [ ] Verify email, resend, login (lockout, rate limit), refresh rotation with reuse detection, logout, forgot/reset (no enumeration), `/auth/me`.
- [ ] Organization settings GET/PUT (name, operating mode, default language, audio retention days).
- [ ] Staff: invite user with role (doctor, nurse, receptionist, org_admin) → invite email → set password.
- [ ] Audit every auth event.

### 1.5 Patients
- [ ] Model + encrypted contact fields + blind indexes + MRN generator (org prefix + sequence).
- [ ] CRUD, search (`q` across name trigram, MRN and phone hash), cursor pagination.
- [ ] Duplicate detection service (scoring per DATABASE_SCHEMA.md § 4.2) + `/patients/duplicates/check`.
- [ ] Allergies, conditions and medications sub-resources (source = `clinician` or `patient_reported`).
- [ ] Timeline v0 (registrations, allergy/condition/medication entries; consultations and documents are added in later phases).
- [ ] Audited reads (`patient.read`) and access history endpoint.

### 1.6 AI provider framework (`app/ai/`)
- [ ] `interfaces/`: all six protocols + result models + `ProviderMeta` + `ProviderError` (see AI_PROVIDERS.md § 2).
- [ ] `registry.py` + `routing.py`: env-based resolution with per-language, per-pair and per-task overrides and fallback chains.
- [ ] `adapters/mock/`: deterministic mocks for all six. `is_mock=true`.
- [ ] Production guard: startup fails if any capability resolves to mock in production.
- [ ] `metering.py`: decorator/context manager writing `ai_usage_records`, with cost estimated from `ai_pricing`.
- [ ] `GET /ai/capabilities`.
- [ ] `import-linter` contracts: modules must not import `app.ai.adapters`; adapters are the only place vendor SDKs appear.
- [ ] Shared adapter contract test suite (`tests/ai_validation/contracts/`), run against the mocks now and against each real adapter later.

### 1.7 Dashboard v0
- [ ] `GET /dashboard/summary`: total patients, patients added today, plus zero-state counters for consultations, approvals, prescriptions, discharge summaries and AI usage (wired to real tables as phases land; each widget says "available from Phase N" until then, rather than showing fake numbers).

### 1.8 Frontend
- [ ] App shell: sidebar with the 11 navigation items from the spec (items for future phases are visible but marked "Coming soon" and disabled; no fake screens), top bar (org, user menu, language), mock-AI banner component driven by `/ai/capabilities`.
- [ ] Auth pages: register, login, verify, forgot, reset, accept invite. Access token in memory, silent refresh.
- [ ] Patients: list + search, create/edit form with live duplicate warning, profile page (tabs: Overview, Allergies, Conditions, Medications, Timeline, Documents (empty until Phase 3)).
- [ ] Settings: organization profile, staff management.
- [ ] Dashboard widgets.
- [ ] Generated API client (`pnpm gen:api`).
- [ ] Design tokens per docs/UI_GUIDE.md (white/blue clinical theme), accessible focus states.

### 1.9 Tests and CI
- [ ] Backend unit + integration: auth flows, lockout, refresh reuse, permission matrix, **tenant isolation suite** (two orgs, every endpoint), patient CRUD, duplicate detection, audit entries written, PHI not in logs (log capture assertion), AI registry routing + fallback + production guard.
- [ ] Frontend component tests: forms, duplicate warning, mock banner.
- [ ] E2E (Playwright): register → verify (Mailpit API) → login → create patient → duplicate warning → dashboard count.
- [ ] CI green.

### 1.10 Docs
- [ ] Update API_DOCUMENTATION.md, DATABASE_SCHEMA.md (if anything changed), TASKS.md, CHANGELOG (`0.1.0`), phase report.

## Exit criteria

- `docker compose up` gives a working app from a clean clone, using `.env.example` defaults.
- Workflow: register → verify → login → add patient → see duplicate warning → profile → dashboard count, all passing in E2E.
- Tenant isolation suite passes, with RLS on for every tenant table.
- Mock banner is visible, and production config with mocks refuses to start (tested).
- CI green: lint, types, tests, security scans.

## External credentials

None required. SMTP uses Mailpit in dev.

## Kickoff prompt for Claude Code

> Read CLAUDE.md, ARCHITECTURE.md, AI_PROVIDERS.md, DATABASE_SCHEMA.md and
> docs/phases/PHASE_1_FOUNDATION.md. Inspect the repository. Then implement Phase 1 step by step
> in the order of the work breakdown, running tests after each step and ticking TASKS.md.
> Stop and ask before any destructive operation. Finish with the phase report.
