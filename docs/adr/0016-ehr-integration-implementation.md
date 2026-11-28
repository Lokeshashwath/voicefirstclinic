# ADR-0016: EHR integration engine: implementation choices

- **Status:** Accepted
- **Date:** 2026-11-28
- **Builds on:** [ADR-0007](0007-ehr-canonical-model-and-outbox.md) (canonical model, connectors, outbox)

## Context
Phase 5 builds the engine that ADR-0007 decided on. Several details were left open: how a worker claims jobs
across tenants under RLS, how the clinical core triggers the outbox without depending on it, how inbound FHIR
is validated, where tokens live, and what a SMART App Launch connection may do.

## Decisions
1. **Approval hook, not an import.** `documents.lifecycle` exposes `register_approval_hook`. The integration
   module registers `outbox.on_document_approved` at app start. The hook runs inside the approval transaction,
   so an approval and its sync jobs commit together, and a failing hook rolls the approval back. Import-linter
   forbids the clinical core from importing `app.integrations`, and connectors from importing clinical modules.
2. **Cross-tenant claim through two SECURITY DEFINER functions.** `claim_sync_jobs(batch, lease)` claims due jobs
   with `FOR UPDATE SKIP LOCKED` and a lease, for active connections only. `webhook_connection_org(id)` resolves an
   inbound webhook to its organization. Both return ids only and are executable by the app role only.
   `synchronization_jobs` and `ehr_connections` therefore have RLS enabled but not FORCEd (the function owner
   reads across tenants). The app role is still bound by `tenant_isolation`. The worker then processes each job
   in a session bound to the job's organization.
3. **Idempotency at three levels.** Unique `idempotency_key` locally (a replayed approval or manual sync finds
   the same job); our identifier on every remote resource with `If-None-Exist` (or search before create);
   REST `Idempotency-Key` header, webhook `X-Event-Id`, HL7 MSH-10 derived from the key. A crash after the EHR
   accepted but before we recorded it is replayed safely (tested).
4. **Outbound needs a linked patient.** Documents reference the patient's id in that EHR. If the patient is
   not linked (by import or review), the job fails permanently with an instruction to link. We never create
   patients in a hospital system.
5. **Inbound validation with strict subset models** of the FHIR R4 resources we read (types and value sets of
   the fields used) instead of the `fhir.resources` package: no new dependency, and any resource that fails is
   rejected and counted, never partially imported. Error messages carry field names, never values.
6. **Tokens cached in process memory** until shortly before expiry, never logged, cleared on credential change
   or a 401. A shared Redis cache is a later optimisation; each worker fetching its own token is acceptable.
7. **SMART App Launch connections are launch-only.** They never sync or search in the background (no user
   token). The user's token from a launch is used once, to read the launched patient for staging, and not
   stored. `iss` must match one of the organization's launch connections, which prevents redirects to arbitrary
   servers. Background sync uses a separate SMART Backend Services or other server-to-server connection.
8. **Field mappings are versioned rows with a fixed transform library** (`date_format`, `code_map`,
   `lookup_table`, `concat`, `split_name`, `unit_convert`, `default`). Nothing is evaluated as code. Dry run
   validates against sample payloads and the canonical models.
9. **Not built in Phase 5:** mTLS (needs certificates mounted per deployment), `$match`, MedicationRequest or
   observation outbound for HL7 (MDM^T02 only), ABDM profiles, desktop agent.

## Consequences
- Workflow F holds by construction: the clinical flow never waits on an EHR.
- Two RLS tables are not FORCEd; the security test lists them explicitly (`OWNER_CLAIM_TABLES`) so any other
  table that skips FORCE still fails the build.
- A real HAPI server is optional for development: CI and Playwright use an in-process fake FHIR server; an
  opt-in contract test runs against HAPI.
