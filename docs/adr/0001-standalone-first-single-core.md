# ADR-0001: Standalone-first, one core for all operating modes

- **Status:** Accepted
- **Date:** 2026-11-27

## Context
The product must serve individual doctors with no EHR (standalone), hospitals with an EHR (integrated), and hospitals connecting gradually (hybrid). Building separate products would triple the work and split the clinical logic.

## Decision
One application and one database schema. The platform owns a complete clinical data model (patients, encounters, consultations, documents). `organizations.operating_mode` (`standalone | integrated | hybrid`) only changes UI visibility and sync policy. EHR connectivity is an optional module at the edge (ADR-0007). Clinical modules must never import the integration module (enforced by import-linter).

## Alternatives considered
- **EHR-as-system-of-record (thin client):** unusable without an EHR, and fragile when the EHR is down.
- **Separate standalone and enterprise editions:** duplicated logic and divergent safety behaviour.

## Consequences
- Standalone works on day one, and EHR downtime never blocks clinical work (Workflow F).
- In hybrid/integrated mode we keep a local copy of clinical documents and must reconcile identities (identifiers, staging, duplicate detection).
