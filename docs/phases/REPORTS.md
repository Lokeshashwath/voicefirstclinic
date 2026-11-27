# Phase Reports

Append one report per completed phase using the template in
[DEVELOPMENT_PLAN.md § Phase report template](../../DEVELOPMENT_PLAN.md#phase-report-template).
The newest report goes at the top.

---

## Phase 1 report: Foundation (2026-11-27)

Branch: `phase-1-foundation`. Not yet tagged `v0.1.0`: that waits for owner review and a green CI run on GitHub.

### 1. Features completed
- **Auth:** register (creates the organization, the doctor profile, and the org_admin + doctor roles), email verification, login with progressive lockout, rotating refresh sessions with reuse detection, logout, forgot/reset password, staff invites, disable user, `/auth/me`. No account enumeration on register, forgot-password or login.
- **Tenancy:** organization-scoped repositories plus PostgreSQL RLS on all clinical tables. The app role is a non-owner without `BYPASSRLS`. Identity tables are scoped in the service layer (ADR-0004 amendment).
- **RBAC:** 17 permissions and 5 system roles, checked per request with no cached permissions, so revocation is immediate.
- **Patients:** CRUD, search (name trigram, MRN, phone via blind index), cursor pagination, encrypted contact data, per-org MRNs, duplicate detection (identifier, phone, name, DOB, gender) with an audited override, allergies, conditions, medications, timeline, and patient access history.
- **Audit:** append-only, monthly-partitioned audit log for every auth event and every patient read or write. Metadata holds field names and IDs only.
- **AI provider framework:** six independent interfaces (ASR, language ID, MT, TTS, LLM, clinical extraction). Routing is configured per capability, language, pair or task. Fallback happens only on transient or rate-limit errors, never on refusals. Every call is metered with a configurable price table. Mock adapters are labelled `is_mock` everywhere, and startup is refused in production while mocks are configured.
- **Dashboard:** patient counts and the AI request count. Widgets for features from later phases say "available from phase N" instead of showing numbers.
- **Frontend:** auth pages, an app shell with all 11 navigation items (future items are disabled, not fake), a mock-AI banner, dashboard, patient list/search/register/profile/edit, a live duplicate warning, allergies pinned in the patient header, and settings (organization and staff).
- **Infrastructure:** compose stack, Dockerfiles, dev Nginx, Celery maintenance tasks, a dev-setup script, and CI.

### 2. Key files
- Backend: `apps/api/app/{core,modules,ai,workers}`, `apps/api/migrations/`, `apps/api/tests/`
- Frontend: `apps/web/src/{app,components,features,lib}`, `apps/web/e2e/`
- Infrastructure: `infra/compose/docker-compose.yml`, `infra/docker/*.Dockerfile`, `infra/nginx/nginx.dev.conf`, `infra/scripts/dev-setup.sh`, `.github/workflows/ci.yml`

### 3. Database changes
Migration `0001`: extensions (citext, pg_trgm, pgcrypto). Tables: organizations, departments, org_sequences, users, permissions, roles, role_permissions, user_roles, doctors, auth_sessions, auth_tokens, patients, patient_identifiers, patient_allergies, patient_conditions, patient_medications, audit_logs and ai_usage_records (both partitioned monthly, with default partitions), and ai_pricing. Also: RLS policies on 8 tenant tables, app-role grants (audit log append-only), the `ensure_monthly_partitions()` function, and the permission and role seed. `alembic check` reports no drift.

### 4. APIs implemented
29 paths under `/api/v1`: auth (11), organizations (2), users and roles (5), patients (15 operations, including sub-resources, timeline, access history and the duplicate check), dashboard, AI capabilities, and health (live/ready). See API_DOCUMENTATION.md, or `/api/v1/docs` when running.

### 5. Tests executed and results
| Suite | Result |
|---|---|
| Backend pytest (unit, integration, security, AI contracts) | **80 passed**, 94% line coverage of `app/` (workers excluded) |
| Tenant isolation (API, RLS read, RLS write, role privileges) | included above; all passing |
| ruff, ruff format, mypy --strict, import-linter (2 contracts), bandit | clean |
| Frontend: ESLint, tsc (strict + noUncheckedIndexedAccess), Vitest | clean; **19 passed** |
| `next build` (production) | success (13 routes) |
| Playwright E2E: register → verify via Mailpit → login → patient → allergy → duplicate refusal → dashboard → search | **1 passed** |
| Full compose stack: images build; API, web, Nginx, worker and beat healthy; readiness OK; maintenance tasks run as the app role | verified manually |

### 6. External credentials required
None for Phase 1. **Every AI capability runs on development-only mocks.** Phase 2 needs accounts and API keys for at least two candidate vendors per capability (ASR, language ID, MT, TTS for kn/en/hi).

### 7. Outstanding issues / known limitations
- CI workflow has not yet run on GitHub. It will run on the first push or PR.
- UI strings are English only. `next-intl` wiring (planned in ARCHITECTURE § 9) is a follow-up.
- Staff role editing exists in the API (`PUT /users/{id}`); the UI only invites and disables.
- Patient merge: the `merged_into_patient_id` column exists, but there is no workflow yet.
- Breached-password check uses a small built-in list. An external k-anonymity check is optional later.
- Production Nginx/TLS config, the production compose file, and backup/restore scripts are scheduled for Phase 6 (DEPLOYMENT.md).
- Windows dev note: use `127.0.0.1`, not `localhost`, for service URLs (2 s IPv6 fallback per connection). Documented in CLAUDE.md.

### 8. Recommended next tasks
1. Owner review of Phase 1 and the open decisions in TASKS.md (especially which AI vendors to trial).
2. Phase 2, step 0: build the synthetic kn/hi/en golden set and implement at least two vendor adapters per capability behind the existing interfaces, then run the eval harness.
3. Wire `next-intl` early in Phase 2, since the translator UI is the first heavily multilingual screen.
