# ADR-0004: Multi-tenancy via organization_id + PostgreSQL row-level security

- **Status:** Accepted
- **Date:** 2026-11-27

## Context
Each organization's patient records must be strictly isolated. A single missed `WHERE` clause must not leak data.

## Decision
Shared database, shared schema, `organization_id` on every tenant table. Defence in depth:
1. A tenant-scoped repository base class always filters by the org from the JWT.
2. PostgreSQL RLS with `FORCE ROW LEVEL SECURITY` and policies keyed on `current_setting('app.current_org_id')`, set per transaction with `SET LOCAL`. The app role has no `BYPASSRLS`.
3. Object storage keys are prefixed by org, and access is via the API only.

Super-admin operations use a separate DB role and code path, fully audited.

## Alternatives considered
- **Schema-per-tenant:** migration fan-out and connection complexity.
- **Database-per-tenant:** strongest isolation, but heavy operations at SaaS scale. Kept as an enterprise deployment option (a dedicated stack).

## Amendment (2026-11-27, Phase 1 implementation)
Identity-layer tables (`organizations`, `users`, roles/permissions, `auth_sessions`, `auth_tokens`, `org_sequences`) are **not** RLS-scoped. Login, token refresh and emailed links must find a user before any tenant is known. These tables hold no clinical data. The service layer filters them by `organization_id` explicitly, and the tenant-isolation suite covers the staff endpoints. `audit_logs` is likewise app-scoped and append-only, because failed logins have no tenant. Every clinical table is RLS-protected (see DATABASE_SCHEMA.md § 2).

## Consequences
- Requires care with connection pooling (always `SET LOCAL` inside a transaction) and with Celery tasks (they must carry and set the org).
- A tenant isolation test suite is mandatory in CI.
