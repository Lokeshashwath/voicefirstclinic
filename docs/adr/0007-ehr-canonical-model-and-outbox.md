# ADR-0007: Canonical clinical model, connector plug-ins, transactional outbox

- **Status:** Accepted
- **Date:** 2026-11-27

## Context
EHRs differ in standards (FHIR R4, HL7 v2, proprietary REST), supported resources and reliability. Sync must never block clinical work, duplicate records, or lose approved documents. External systems must never modify our clinical records without validation and authorization.

## Decision
- An internal **canonical model**. Each connector maps canonical ↔ external. The core app never sees FHIR or HL7.
- A **Connector protocol** with capability discovery. Unsupported operations are disabled, not attempted.
- **Transactional outbox:** approval and the `synchronization_jobs` row are written in one DB transaction. A worker delivers with exponential backoff, leases and error classification.
- **Idempotency:** key `{connection}:{type}:{id}:v{version}`, unique locally and sent as an identifier for conditional create remotely.
- **Inbound staging:** external data lands in `external_records` and needs an authorized link/import action (or an admin-approved mapping rule) before it touches clinical tables.
- First connectors: FHIR R4 + REST, then webhooks, then HL7 v2 (MLLP). SMART on FHIR for auth and launch where supported.

## Consequences
- Workflow F (independent operation) is achieved by design.
- More moving parts (worker, logs, dashboard), but every failure is observable.
