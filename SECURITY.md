# Security, Privacy & Compliance

> **No certification is claimed.** This document describes the controls the platform
> implements and the compliance assessment that must be completed **before production
> use with real patient data**.

Reporting a vulnerability: email the security contact configured in `SECURITY_CONTACT`
(to be set by the owner). Do not open public issues for vulnerabilities.

## 1. Threat model summary

| Asset | Threats | Primary controls |
|---|---|---|
| Patient records and clinical documents | Cross-tenant leak, insider snooping, exfiltration | RBAC, tenant scoping + RLS, audit logs, patient access history, encryption |
| Audio recordings | Over-retention, unauthorized playback | Consent gating, not retained by default, encrypted object storage, signed URLs |
| Credentials and sessions | Credential stuffing, token theft, session fixation | argon2id, lockout, rate limits, short JWT, rotating refresh with reuse detection, MFA (Phase 6) |
| AI outputs | Fabricated facts, mistranslation, prompt injection via transcripts | Provenance + source validation, doctor approval, uncertainty flags, prompt isolation |
| EHR integration | Malicious or malformed inbound data, credential leakage, replay | Validation, staging, HMAC/OAuth, encrypted credentials, idempotency |
| Infrastructure | Exposed services, unpatched images, lost backups | Nginx-only ingress, private Docker network, image scanning, encrypted off-site backups |

## 2. Authentication and session security

- Passwords: argon2id; minimum length 12; checked against a breached-password list (k-anonymity API or local list, configurable).
- Lockout: 5 failed attempts → exponential backoff lock. Every failure is audited.
- Access token: JWT (EdDSA or RS256), 15-minute expiry, held in memory on the client (never in localStorage).
- Refresh token: opaque random value, stored hashed. Sent as an `HttpOnly; Secure; SameSite=Strict; Path=/api/v1/auth` cookie. It rotates on each use, and reuse of an old token revokes the whole token family.
- Email verification required before clinical features unlock. Password reset tokens are single use, last 30 minutes, and reset revokes all sessions.
- No account enumeration: forgot-password and register responses are indistinguishable in timing and content.
- MFA (TOTP) in Phase 6. Org policy can require it for `note:approve`, `rx:sign` and `org:manage` roles.
- WebSocket auth uses one-time, 60-second tickets bound to user, session and origin.
- Idle timeout is configurable (default 30 minutes), with a lock-screen pattern on shared clinic devices.

## 3. Authorization and tenant isolation

- RBAC with fine-grained permissions (see DATABASE_SCHEMA.md § 4.1). Checks run in router dependencies, and services re-check sensitive actions (approve, sign, sync, delete).
- Resources from another tenant return `404` (no existence oracle).
- Isolation has three layers: app repository scoping, PostgreSQL RLS (`FORCE ROW LEVEL SECURITY`) and object-key prefixes. A CI test suite attempts cross-tenant reads and writes on every endpoint (see docs/TESTING.md).
- Super-admin access uses a separate DB role and router. Every action is audited and the org admin can see it.

## 4. Data protection

| Layer | Control |
|---|---|
| In transit | TLS 1.2+ (TLS 1.3 preferred) at Nginx, HSTS, secure ciphers. Internal Docker network traffic stays on a private bridge. TLS to every external provider and EHR. |
| At rest: disk | VPS volume encryption (LUKS) for the Postgres, MinIO and backup volumes |
| At rest: fields | App-level AES-256-GCM envelope encryption for identifiers and contact data (`_enc` columns), EHR credentials, and MFA secrets. Blind-index HMAC for equality search. |
| At rest: objects | Every object (audio, PDFs, uploads, signatures) is encrypted by the app before upload with a per-object data key wrapped by a master key (`ENCRYPTION_MASTER_KEY`, KMS later). See ADR-0012. |
| Keys | Master keys come from environment or secret files, never the repo. Key IDs are stored with ciphertext to support rotation. A rotation runbook is in DEPLOYMENT.md. |
| Backups | `pg_dump` + object sync, encrypted (age/GPG) before leaving the host, kept off-site, restore drill monthly |
| Logs | structlog PHI-redaction filter. Only IDs are logged, never names, phones, transcripts or note content. Provider request and response bodies are never logged. |
| Browser | Strict CSP, `X-Content-Type-Options`, `Referrer-Policy: no-referrer`, `Permissions-Policy` (microphone only on the app origin), no third-party analytics on clinical pages |
| Uploads | MIME allow-list, size limits, server-side content sniffing, AV-scan hook (ClamAV container, Phase 6), served only through signed URLs with `Content-Disposition: attachment` |

## 5. Audit and accountability

- `audit_logs` is append-only. It covers every read and write of patient data, document approvals, signatures, sync jobs, exports, logins, permission changes, consent changes and audio purges.
- **Patient data access history** is available per patient (`/patients/{id}/access-history`).
- Clinical document version history is immutable, with a SHA-256 per version.
- AI-generated content is identifiable at item level (`provenance`, `ai_generated`, `ai_meta`) and on PDFs ("AI-assisted draft, reviewed and approved by …").

## 6. Consent and audio

- Recording cannot start without a recorded `audio_recording` + `ai_processing` consent for the patient, or for the anonymous translation session.
- The consent notice is shown in the patient's language. Its text version is stored.
- Audio is **not retained by default**. Retention requires org policy (`audio_retention_days > 0`) **and** `audio_retention` consent. A Celery beat job purges audio past `retain_until`, and each purge is audited.
- Consent withdrawal stops recording immediately and schedules purge of retained audio.

## 7. Clinical safety controls

Covered in detail in [docs/CLINICAL_SAFETY.md](docs/CLINICAL_SAFETY.md). In summary: no autonomous diagnosis,
prescription finalization or signing; source-linked provenance; `not_documented` instead of
guesses; uncertainty flags; clarification-gated prescriptions; original transcripts always kept.

### AI-specific security

- **Prompt injection:** transcripts and EHR data are untrusted input. They are passed as
  delimited data, never concatenated into instructions. Output must match a strict schema, and
  unknown fields are rejected. Model output never triggers actions directly. All actions
  go through normal authorized API calls by a human.
- **Data minimization:** send providers only what the task needs (e.g. no patient name or phone in scribe prompts; use pseudonymous IDs).
- **Vendor terms:** before a provider gets real PHI, record its data-retention, training-use and residency terms in an ADR.
- **Mock providers** cannot run in production (startup guard).

## 8. Regulatory assessment (before production)

These must be assessed with qualified legal and regulatory advice. Status is tracked in TASKS.md (Phase 6).

| Area | What to assess |
|---|---|
| **Digital Personal Data Protection Act, 2023 (India)** and its Rules | Notice and consent, purpose limitation, data principal rights (access, correction, erasure, grievance), breach notification, data fiduciary obligations (possible Significant Data Fiduciary status), processor contracts with AI vendors, cross-border transfer restrictions, children's data. Check the current notification status and compliance timelines of the Rules. |
| **ABDM** (Ayushman Bharat Digital Mission) | ABHA linking, HIP/HIU integration via the ABDM sandbox and certification process, consent-manager flows, Health Data Management Policy alignment, FHIR profiles required by ABDM (NRCeS) |
| **IT Act, 2000 + SPDI Rules, 2011** | Reasonable security practices for sensitive personal data (health information) |
| **Telemedicine Practice Guidelines, 2020** | If used for remote consultations |
| **Prescription regulations** | NMC guidance (e.g. legible prescriptions, generic names), Drugs and Cosmetics Rules (scheduled drugs), state requirements for e-prescriptions and digital signatures |
| **Medical device regulation (CDSCO, Medical Devices Rules, 2017)** | Whether any feature (e.g. drug interaction alerts, dosage validation) makes the software a regulated medical device (SaMD), and its risk class |
| **Medical record retention** | Applicable retention periods. Configure org policies to match. |
| **Other markets** | HIPAA (US), GDPR (EU), and other local laws before selling outside India |

Do not market the product as "DPDP compliant", "ABDM certified", "HIPAA compliant" etc.
until the relevant assessment or certification is complete.

## 9. Secure development

- Secrets only in `.env` or secret files. `.gitignore` covers `.env*`, `*.pem`, `*.key`, `audio/`, `eval-reports/`, `*.wav`, `*.webm`.
- CI: `gitleaks` secret scan, `pip-audit` + `pnpm audit`, `bandit`, Trivy image scan, Dependabot.
- Code review required on `main`. Migrations, auth, permissions and crypto changes require a second reviewer.
- Synthetic data only, generated by `apps/api/tests/fixtures/synthetic.py` (Faker `en_IN` + scripted kn/hi dialogues).
- Security tests (Phase 1 onwards): authZ matrix, tenant isolation, IDOR, rate limits, CSRF, JWT tampering, upload validation, header checks.
- Pre-production: an external penetration test before the first real-patient deployment.

## 10. Incident response (outline)

1. Detect (alerts on auth anomalies, audit anomalies, error spikes).
2. Contain (revoke sessions/keys, disable connections, block IPs).
3. Assess scope using audit logs.
4. Notify affected organizations, and regulators and data principals as required by applicable law (DPDP breach-notification obligations).
5. Post-incident review → ADR or runbook update.
