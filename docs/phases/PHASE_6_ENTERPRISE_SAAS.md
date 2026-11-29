# Phase 6: Enterprise SaaS & Production Readiness

**Release:** `v1.0.0` · **Prerequisite:** Phase 5 (MVP complete)

## Goal

Make the platform commercially deployable. That means subscriptions and usage limits, hospital
administration with departments, enterprise security (MFA, deletion workflows, retention
admin), reports, white-label options, per-org AI provider overrides, a completed compliance
assessment and an approved production deployment.

## Work breakdown

### 6.1 Subscriptions and usage (modular, no hardcoded pricing)
- [x] Migrations: `plans`, `subscriptions`, `usage_counters`.
- [x] Plan **features and limits** as data (seeded keys: `individual`, `clinic`, `hospital`, `enterprise`). Prices are entered by a super admin; none are hardcoded.
- [x] Entitlement service: `can(org, feature)`, `within_limit(org, metric)`, enforced in routers (e.g. EHR integrations only on hospital/enterprise; doctor seat counts; AI minutes).
- [x] Usage aggregation from `ai_usage_records` and domain events → `usage_counters`. Usage page.
- [x] Billing provider adapter interface (`BillingProvider`). Implementation is chosen later (e.g. Razorpay or Stripe), with a manual invoicing adapter as the default.

### 6.2 Hospital administration
- [x] Departments (CRUD, assign doctors/staff), department-scoped roles, department filters in lists and reports.
- [x] Org admin console: users, roles, custom roles (permission picker), sessions (force logout), audit viewer, patient access history.
- [x] Shared clinical templates (prescription templates, note phrase templates) at org level.

### 6.3 Enterprise security
- [x] TOTP MFA + recovery codes. Org policy can require MFA for approver roles. Step-up auth on approve/sign.
- [x] Data deletion workflow: request → second approver → legal-hold check → execute (crypto-shred object keys, delete or anonymize rows per scope) → certificate in audit.
- [x] Retention admin UI (audio days, staged records, record retention per policy) + purge job reports.
- [x] Data principal requests (DPDP): access export (patient data package), correction workflow, grievance contact.
- [~] ClamAV upload scanning, CSP hardening, dependency and image scanning gates, an external penetration test before go-live. Built; the pen test is open (docs/compliance/PEN_TEST.md).
- [x] Super admin console (tenant lifecycle, suspension, plan assignment), with a separate DB role and full audit (ADR-0017).

### 6.4 AI provider overrides and analytics
- [x] `ai_provider_settings`: per-org overrides (enterprise), validated against configured adapters and eval reports.
- [x] Reports: consultations per doctor/department, approval turnaround, AI usage and estimated cost per capability, translation warning rates, sync health.

### 6.5 White-label and API access
- [x] Org branding (logo, colours within accessible contrast limits, PDF letterhead, custom domain via Nginx config template).
- [x] API access for EHR partners: OAuth client credentials for org-scoped API clients, scopes, per-client rate limits, partner docs.

### 6.6 Multi-tenancy validation
- [x] Extended tenant isolation suite (all Phase 2–6 endpoints, WS, object storage, Celery tasks, reports). HTTP operations generated from OpenAPI; tests/security/test_isolation_channels.py and the WS ticket test cover the rest.
- [x] Load test (k6/Locust): concurrent translation sessions, scribe jobs, sync throughput. Size the VPS from the results.

### 6.7 Compliance and production
- [~] Complete the regulatory assessment in SECURITY.md § 8 with qualified advisers. Record outcomes and open actions in `docs/compliance/`. Prepared for advisers; not reviewed.
- [~] Vendor DPAs and processor agreements for every AI provider and hosting provider. Tracker in docs/compliance/PROCESSORS.md; none signed.
- [x] Production runbooks: deploy, rollback, restore drill, key rotation, incident response, on-call (docs/runbooks/).
- [~] Monitoring and alerting live. Backups verified by a restore drill. Configured and validated (promtool); goes live with the server; first drill pending.
- [ ] **Production deployment only after explicit approval.**

## Exit criteria

Entitlements enforced; MFA and deletion workflows tested; isolation suite extended and green;
load test report; pen test findings resolved or accepted; compliance assessment documented;
approved production deployment of `v1.0.0`.

## Kickoff prompt for Claude Code

> Read CLAUDE.md, SECURITY.md, DEPLOYMENT.md and docs/phases/PHASE_6_ENTERPRISE_SAAS.md.
> Build 6.1 → 6.6. For 6.7, prepare the documents and runbooks, but do not deploy to production
> without explicit approval.
