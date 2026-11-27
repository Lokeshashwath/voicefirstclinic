# Changelog

All notable changes to this project are documented here.
Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versioning: [SemVer](https://semver.org/).

## [Unreleased]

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
