# ADR-0017: Platform console runs as a narrower database role

- **Status:** Accepted
- **Date:** 2026-11-29
- **Deciders:** Engineering (Phase 6 follow-up); owner to review

## Context
The platform console (`/api/v1/admin/*`, super admins only) manages tenants: plans, subscriptions, suspension.
It works across organizations, binding one tenant at a time for RLS. It ran as the application role, which can
read every clinical table once a tenant is bound. A bug in a platform endpoint, or a stolen super-admin
session, could therefore have reached patient data. The Phase 6 plan asked for a separate database role.

## Decision
Migration 0013 creates `<app role>_platform`: NOLOGIN, NOBYPASSRLS, no default privileges. It gets explicit
grants on tenant-lifecycle tables only, with column lists that leave out encrypted and secret columns. The app
role is a member, and `get_platform_session` runs `SET LOCAL ROLE` once `require_super_admin` has passed. The
role is applied again at the start of every transaction in that session. RLS still applies.

## Alternatives considered
- **A second login role and connection pool.** This gives the same isolation but needs another secret, another
  pool and more configuration in every environment. `SET LOCAL ROLE` from the existing connection is
  transaction-scoped and cannot leak into pooled connections.
- **BYPASSRLS for the console.** Rejected: that widens access instead of narrowing it.

## Consequences
- A platform query against a clinical table fails with "permission denied". Tests assert this for the clinical
  tables, the secret columns and deleting audit rows.
- A new platform feature that needs another table must add a grant in a migration. That is deliberate.
- Restores need the role to exist on the target cluster: `pg_dump` carries grants but not roles (see the
  backup-restore runbook).
