# ADR-0006: Approval-gated, versioned clinical documents

- **Status:** Accepted
- **Date:** 2026-11-27

## Context
AI must never finalize or sign clinical documents. Every change must be traceable, and approved documents must not change silently.

## Decision
A shared `ClinicalDocumentService` used by clinical notes, prescriptions and discharge summaries:
- status machine `draft → approved | rejected`, and `approved → amended` (a new linked draft)
- every save creates an immutable `clinical_document_versions` row (JSON snapshot, SHA-256, origin: `ai_generated`, `ai_regenerated_section`, `human_edit`, `approval`, `amendment`)
- approval requires an authenticated human with the right permission, an idempotency key, the `If-Match` version, optional re-auth, and document-specific gates (e.g. zero open prescription clarifications, also enforced by a DB CHECK constraint)
- item-level provenance and source links inside the content
- approval emits `on_document_approved` (used by PDF generation and the EHR outbox)

## Consequences
- One implementation of the safety-critical workflow, with no duplicated business logic.
- Storage grows with versions (acceptable; the JSON bodies are small).
