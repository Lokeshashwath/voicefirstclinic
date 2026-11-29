# Data protection impact assessment (draft)

**Status: engineering draft for review by the privacy adviser.**

## Processing described
| Data | Source | Purpose | Stored where | Retention (default) |
|---|---|---|---|---|
| Patient demographics and contact | Clinic staff, EHR import | Identification, records | PostgreSQL (contact fields encrypted) | Until erasure or account closure |
| Consultation audio | Microphone (consent-gated) | Speech recognition | Not stored by default (organization setting, days) | 0 days by default |
| Transcripts and translations | AI speech and translation | Conversation record, note drafting | PostgreSQL | With the record; redacted on erasure |
| Clinical notes, prescriptions, discharge summaries | AI drafts + doctor edits and approval | Clinical record | PostgreSQL + encrypted PDFs | Statutory retention (to confirm) |
| Allergies, conditions, medications | Staff, prescriptions, EHR import (reviewed) | Safety checks, history | PostgreSQL | With the record |
| Audit log | System | Accountability | PostgreSQL, append-only | Per policy (to confirm) |
| Staff accounts | Registration, invites | Access | PostgreSQL | Account lifetime |
| AI usage records | System | Billing, quality | PostgreSQL | Per policy |

## Risks and controls
| Risk | Likelihood / impact | Controls in the product | Residual |
|---|---|---|---|
| Cross-tenant data exposure | Low / high | Row-level security on every tenant table, tenant-scoped repositories, full-endpoint isolation test suite (100+ operations) | Low |
| AI error leads to clinical harm | Medium / high | Drafts only; doctor approves and signs; provenance per item; clarifications for ambiguity; citations verified; mock providers refused in production | Medium: clinician review is the control; train users |
| Vendor retains or trains on health data | Medium / high | Contractual settings (PROCESSORS.md); minimum data sent | Depends on contracts |
| Account takeover | Medium / high | Argon2 passwords, lockout, MFA + step-up for approvals, session revocation, org-wide MFA policy | Low with MFA enforced |
| Breach of stored files | Low / high | Per-object data keys wrapped by the master key; crypto-shredding on erasure; key rotation | Low |
| Over-retention | Medium / medium | Audio off by default; retention settings and nightly purge with reports; erasure workflow | Low |
| Inbound EHR data corrupts records | Low / medium | Validation, staging, human review before import, never auto-merge | Low |
| Insider misuse | Low / high | Least-privilege roles, custom roles cannot exceed the creator's permissions, audit log with reads, patient access history | Medium: needs organizational review of audit logs |

## Recommendations before go-live
1. Sign the vendor agreements and apply the settings in PROCESSORS.md.
2. Require MFA for approvers by default for hospital customers.
3. Confirm retention periods and configure them; document erasure limits in the patient notice.
4. Train clinicians that AI output is a draft; keep the "AI-assisted" labels on documents.
