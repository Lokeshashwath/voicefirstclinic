# Phase 5: EHR Integration Engine (MVP Priority 4)

**Release:** `v0.5.0` (**MVP complete**) · **Prerequisite:** Phase 4 · **Next:** [Phase 6: Enterprise SaaS](PHASE_6_ENTERPRISE_SAAS.md)

## Goal

**Workflow E:** an authorized hospital connects a compatible test EHR (HAPI FHIR), retrieves
patient information, and syncs doctor-approved documents.
**Workflow F:** when the EHR is unavailable, translation and documentation keep working.
Failed syncs are queued, retried and reported, with no duplicates and no losses.

Order inside the phase follows the MVP priority: **FHIR + REST first**, then webhooks, then HL7 v2.

## Scope

**In:** canonical model, connector SDK + contract tests, FHIR R4 connector (discovery, auth incl.
SMART Backend Services and SMART App Launch), REST connector (declarative), webhook connector,
HL7 v2 MLLP connector, field mapping engine, transactional outbox sync with retry and idempotency, external
record staging, Integrations dashboard, HAPI FHIR test stack, operating-mode behaviours (hybrid/integrated).

**Out:** ABDM HIP/HIU certification (separate track), desktop agent (later).

## Work breakdown

### 5.1 Foundation
- [ ] Migrations: `ehr_connections`, `ehr_field_mappings`, `synchronization_jobs`, `synchronization_logs`, `external_records` (+ RLS).
- [ ] `integrations/canonical/` models + converters from our domain models (notes, prescriptions, discharge, patient, allergies, conditions, meds, observations, encounters).
- [ ] `Connector` protocol, registry, `ConnectorError` kinds, shared **connector contract test suite**.
- [ ] Credential encryption, token cache, connection test endpoint, capability storage.

### 5.2 Outbox and sync worker
- [ ] Implement `on_document_approved` (the Phase 3 hook): if the org mode is integrated/hybrid and the connection's sync policy says auto, insert the job in the same transaction.
- [ ] Manual sync endpoint (approved documents only; `sync:approve`).
- [ ] Worker: `FOR UPDATE SKIP LOCKED` polling, leases, exponential backoff + jitter, max attempts, error classification, sanitized logs, audit.
- [ ] Idempotency keys + uniqueness. Amendments create new versioned jobs.
- [ ] Alerts: `auth` errors pause the connection; permanent failures are listed on the dashboard; dashboard counters.

### 5.3 FHIR R4 connector
- [ ] CapabilityStatement discovery → capabilities matrix.
- [ ] Patient search/read, `$match` if available, and fetch bundle (AllergyIntolerance, Condition, MedicationStatement/Request, Observation, Encounter).
- [ ] Inbound → validate (`fhir.resources`) → stage as `external_records` → review UI → link/import (duplicate check from Phase 1).
- [ ] Outbound: Composition document Bundle when supported, otherwise DocumentReference + PDF; MedicationRequest per prescription item; conditional create with identifiers.
- [ ] Auth: bearer/basic, OAuth client credentials, **SMART Backend Services** (`private_key_jwt`), **SMART App Launch** (EHR launch + standalone, PKCE) → open the consultation workspace with patient context.

### 5.4 REST connector
- [ ] Declarative endpoint config + field mappings + transforms library (safe, no code execution) + dry-run validation.
- [ ] A sample "mock hospital REST API" (FastAPI container in test compose) to exercise it.

### 5.5 Webhooks
- [ ] Outbound event delivery via the outbox, with HMAC signatures and replay protection.
- [ ] Inbound receiver: signature verify → mapping → staging.

### 5.6 HL7 v2
- [ ] MLLP listener/sender container. ADT A01/A03/A04/A08 inbound → staging. MDM^T02 outbound document. ACK handling and control-ID idempotency.
- [ ] Test with synthetic HL7 messages.

### 5.7 Operating modes
- [ ] Hybrid/integrated: patient search shows local + EHR results (EHR results labelled), import flow, Integrations menu visible, auto-sync per document type.
- [ ] Standalone: integration UI hidden. Nothing in the clinical flow depends on integrations (enforced by import-linter).

### 5.8 Frontend: EHR Integrations
- [ ] Connections list with health; setup wizard (type → endpoint → auth → test → capabilities → sync policy → mappings).
- [ ] Mapping editor with dry run.
- [ ] Jobs table (filters, logs, retry/cancel), staged records review.
- [ ] Sync status badge on each approved document ("Synced to <EHR> · <time>", "Queued", "Failed: action needed").

### 5.9 Tests
- [ ] Contract suite against FHIR (HAPI), REST (mock API), webhook (local receiver), HL7 (synthetic MLLP peer).
- [ ] Mapping transforms, validation errors, inbound malformed data rejected.
- [ ] Security: connector cannot write clinical tables directly (architecture test); inbound data never auto-merges; credentials never returned by the API or in logs; webhook signature/replay tests.
- [ ] **E2E Workflow E** and **Workflow F** exactly as INTEGRATION_GUIDE.md § 8 describes, including "succeeds exactly once" after an outage, and a duplicate-approval replay that doesn't create a second remote document.

## Exit criteria (MVP complete)

Workflows A–F all pass. Sync dashboard shows accurate states. Outage test shows no loss and no duplicates.
Tag `v0.5.0` after the phase report is approved.

## External credentials

None for HAPI tests. Real hospital EHR credentials and SMART client registration come per customer.

## Kickoff prompt for Claude Code

> Read CLAUDE.md, INTEGRATION_GUIDE.md, docs/adr/0007, DATABASE_SCHEMA.md § 4.6 and
> docs/phases/PHASE_5_EHR_INTEGRATION.md. Bring up the HAPI test stack. Build 5.1 → 5.9 in order,
> FHIR and REST before webhooks and HL7. Run tests after each step.
