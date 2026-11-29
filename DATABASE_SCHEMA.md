# Database Schema (PostgreSQL 16)

This is the normalized relational model shared by **all three operating modes**.
Migrations live in `apps/api/migrations` (Alembic). The **Phase** column shows when each
table is introduced. Tables are created only when the phase that needs them begins.

## 1. Conventions

| Convention | Rule |
|---|---|
| Primary keys | `id uuid` generated in the app as UUIDv7 (time-ordered, index friendly) |
| Tenancy | Every tenant-scoped table has `organization_id uuid NOT NULL REFERENCES organizations(id)` |
| Timestamps | `created_at timestamptz NOT NULL DEFAULT now()`, `updated_at timestamptz NOT NULL` (trigger-maintained) |
| Actors | `created_by uuid NULL REFERENCES users(id)`, `updated_by` where edits matter |
| Soft delete | `deleted_at timestamptz NULL` on user-facing entities (patients, documents, users). Partial indexes `WHERE deleted_at IS NULL`. Clinical documents are never hard-deleted except through an approved data deletion workflow. |
| Enums | PostgreSQL `text` + `CHECK` constraints (easier migrations than native enums) |
| JSON | `jsonb` only for versioned document bodies, settings, and provider metadata. Queryable clinical facts get real columns. |
| Encrypted fields | Suffix `_enc` (bytea, AES-256-GCM via app envelope encryption). Searchable equality uses a companion `_hash` (HMAC-SHA256 blind index). |
| Names | snake_case, plural table names |
| Extensions | `pgcrypto`, `citext`, `pg_trgm` |

## 2. Tenancy enforcement (RLS)

```sql
-- applied to every tenant-scoped table by a migration helper
ALTER TABLE patients ENABLE ROW LEVEL SECURITY;
ALTER TABLE patients FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON patients
  USING (organization_id = current_setting('app.current_org_id', true)::uuid)
  WITH CHECK (organization_id = current_setting('app.current_org_id', true)::uuid);
```

- **RLS-protected tables (Phase 1):** `departments`, `doctors`, `patients`, `patient_identifiers`, `patient_allergies`, `patient_conditions`, `patient_medications`, `ai_usage_records`. Every later clinical table is added to this list.
- **Identity-layer tables without RLS:** `organizations`, `users`, `roles`, `permissions`, `role_permissions`, `user_roles`, `auth_sessions`, `auth_tokens`, `org_sequences`. These must be read before a tenant is known (login, token refresh, email links). The service layer always filters them by `organization_id` explicitly, and the tenant-isolation test suite covers them. `audit_logs` is also not RLS-scoped, because failed logins have no tenant. It is append-only, and reads are always filtered by organization.
- The app connects as role `app_user` (no ownership, no `BYPASSRLS`). Migrations run as `app_owner`.
- Each request transaction runs `SET LOCAL app.current_org_id = '<org uuid>'`.
- Super-admin (platform console) operations use a separate code path (`/api/v1/admin/*`) and run as the NOLOGIN role
  `<app role>_platform` (migration 0013, ADR-0017), entered with `SET LOCAL ROLE` once the caller is verified as a super
  admin. It holds only plans, subscriptions, usage_counters, organizations (read/update), roles, user_roles, selected
  columns of users, auth_sessions, ehr_connections and ai_usage_records, and audit_logs (read/insert). No clinical table,
  no encrypted or secret column. RLS still applies. Every action is audited.
- `audit_logs`: `app_user` has `INSERT, SELECT` only (no `UPDATE/DELETE`).

## 3. Entity overview

```
organizations ─┬─< departments
               ├─< users >─< user_roles >── roles ─< role_permissions >── permissions
               │      └── doctors
               ├─< patients ─┬─< patient_identifiers
               │             ├─< patient_allergies / patient_conditions / patient_medications / observations
               │             ├─< encounters ─< consultations ─< consultation_participants
               │             │                      ├─< audio_sessions
               │             │                      ├─< transcripts ─< translations
               │             │                      └─< clinical_notes
               │             ├─< prescriptions ─< prescription_items >── medicine_catalogue
               │             ├─< discharge_summaries (per inpatient encounter)
               │             ├─< medical_documents
               │             └─< consent_records
               ├─< translation_sessions (patient optional) ─< transcripts
               ├─< ehr_connections ─┬─< ehr_field_mappings
               │                    ├─< synchronization_jobs ─< synchronization_logs
               │                    └─< external_records
               ├─< audit_logs, ai_usage_records
               └── subscriptions >── plans
clinical_document_versions ── (clinical_notes | prescriptions | discharge_summaries)
```

## 4. Tables

### 4.1 Identity, tenancy, access (Phase 1)

**organizations**: tenant root (not RLS-scoped; access is restricted in the app)
| Column | Type | Notes |
|---|---|---|
| id | uuid PK | |
| name | text NOT NULL | |
| slug | citext UNIQUE | |
| org_type | text | `individual`, `clinic`, `hospital`, `enterprise` |
| operating_mode | text NOT NULL DEFAULT 'standalone' | `standalone`, `integrated`, `hybrid` |
| country_code | char(2) DEFAULT 'IN' | |
| timezone | text DEFAULT 'Asia/Kolkata' | |
| default_language | text DEFAULT 'en' | BCP-47 |
| audio_retention_days | int NOT NULL DEFAULT 0 | 0 = do not retain audio after processing |
| settings | jsonb NOT NULL DEFAULT '{}' | approval re-auth policy, letterhead, enabled languages, record retention |
| status | text | `active`, `suspended`, `closed` |
| created_at, updated_at, deleted_at | | |

**departments** (Phase 6, created early as nullable FK targets): `id, organization_id, name, code, parent_id, deleted_at`

**users**
| Column | Type | Notes |
|---|---|---|
| id | uuid PK | |
| organization_id | uuid NULL FK | NULL only for platform super admins |
| email | citext NOT NULL | UNIQUE (global) |
| password_hash | text NOT NULL | argon2id |
| full_name | text NOT NULL | |
| phone_enc / phone_hash | bytea / bytea | |
| preferred_language | text DEFAULT 'en' | |
| status | text | `pending_verification`, `invited`, `active`, `disabled` |
| email_verified_at, last_login_at | timestamptz | |
| failed_login_count | int DEFAULT 0 | |
| locked_until | timestamptz | lockout after repeated failures |
| mfa_enabled / mfa_secret_enc | bool / bytea | Phase 6 |
| created_at, updated_at, deleted_at | | |

**roles**: `id, organization_id NULL (NULL = system role), key, name, is_system`. System roles: `super_admin`, `org_admin`, `doctor`, `nurse`, `receptionist`. UNIQUE `(organization_id, key)`.

**permissions**: `id, key UNIQUE, description`. Examples: `patient:read`, `patient:write`, `consultation:conduct`, `translation:use`, `note:edit`, `note:approve`, `rx:draft`, `rx:sign`, `discharge:approve`, `document:read`, `integration:manage`, `sync:approve`, `audit:read`, `org:manage`, `user:manage`, `billing:manage`.

**role_permissions**: `role_id, permission_id`, PK on both.

**user_roles**: `id, user_id, role_id, organization_id, department_id NULL`. UNIQUE `(user_id, role_id, department_id)`.

**doctors**
| Column | Type | Notes |
|---|---|---|
| id | uuid PK | |
| organization_id, user_id | uuid | `user_id` UNIQUE |
| registration_number | text | medical council registration number |
| registration_council | text | e.g. State Medical Council |
| specialization, qualifications | text | |
| department_id | uuid NULL | |
| languages_spoken | text[] | |
| signature_storage_key | text NULL | encrypted signature image in object storage |

**auth_sessions**: `id, user_id, refresh_token_hash, family_id, user_agent, ip, created_at, last_used_at, expires_at, revoked_at, revoked_reason`. If a rotated token is reused, the whole `family_id` is revoked.

**auth_tokens**: `id, user_id, purpose ('email_verify'|'password_reset'|'invite'), token_hash, expires_at, used_at`. Single use, short expiry. Issuing a new token invalidates older unused tokens for the same purpose.

**org_sequences**: `organization_id, name, last_value` (PK on the first two). Per-organization counters incremented atomically with `INSERT … ON CONFLICT DO UPDATE … RETURNING`. Used for MRNs (`P000001`, `P000002`, …).

### 4.2 Patients (Phase 1)

**patients**
| Column | Type | Notes |
|---|---|---|
| id | uuid PK | |
| organization_id | uuid NOT NULL | |
| mrn | text NOT NULL | org-unique medical record number (generated) |
| given_name, family_name | text | |
| full_name_search | text | normalized lowercase, transliteration-friendly; GIN trigram index |
| date_of_birth | date NULL | |
| age_reported_years | smallint NULL | when DOB unknown; age is otherwise derived, never stored |
| gender | text | `male`, `female`, `other`, `unknown` |
| phone_enc / phone_hash | bytea | blind index for duplicate detection |
| email_enc / email_hash | bytea | |
| address_enc | bytea | encrypted JSON (line, city, district, state, pincode) |
| preferred_language | text | |
| emergency_contact_enc | bytea | encrypted JSON (name, relation, phone) |
| medical_history_summary | text | free-text history as entered (structured facts live in child tables) |
| source | text | `local`, `ehr` |
| merged_into_patient_id | uuid NULL | duplicate merge |
| created_at, updated_at, deleted_at, created_by | | |

Indexes: UNIQUE `(organization_id, mrn)`; `(organization_id, phone_hash)`; `(organization_id, date_of_birth)`; GIN `(full_name_search gin_trgm_ops)`.

**Duplicate detection** (service layer): on create/update, score candidates on exact `phone_hash` (+40), trigram name similarity > 0.8 (+40) or > 0.6 (+30), same DOB (+30), same gender (+5) and identifier match (+100). A score of 70 or more returns `409 possible_duplicate` with the candidates. The user can confirm "create anyway" (audited) or open the existing record.

**patient_identifiers**: `id, organization_id, patient_id, system, value_enc, value_hash, is_primary, created_at`. `system` ∈ `mrn`, `abha_number`, `abha_address`, `ehr:<connection_id>`, `other`. UNIQUE `(organization_id, system, value_hash)`. **Aadhaar numbers are never stored.**

**patient_allergies**: `id, organization_id, patient_id, substance_text, substance_code, code_system, reaction, severity ('mild'|'moderate'|'severe'|'unknown'), clinical_status ('active'|'inactive'|'resolved'), verification_status ('unconfirmed'|'confirmed'|'refuted'|'entered_in_error'), source ('patient_reported'|'clinician'|'ehr'), source_document_type, source_document_id, recorded_by, recorded_at, deleted_at`

**patient_conditions**: `id, organization_id, patient_id, encounter_id NULL, display_text, code, code_system ('icd10'|'snomed'|...), clinical_status, verification_status, onset_date, abatement_date, source, source_document_type, source_document_id, recorded_by, recorded_at`

**patient_medications**: `id, organization_id, patient_id, medicine_id NULL, name_text, dose_text, route, frequency_text, status ('active'|'stopped'|'completed'|'unknown'), start_date, end_date, source ('patient_reported'|'prescribed'|'ehr'), prescription_item_id NULL, recorded_by, recorded_at`

**observations** (Phase 3): `id, organization_id, patient_id, encounter_id NULL, consultation_id NULL, category ('vital-signs'|'laboratory'|'exam'|...), code, code_system, display_text, value_numeric, value_unit, value_text, effective_at, source, provenance, recorded_by`

### 4.3 Encounters, consultations, consent (Phase 2–3)

**encounters**: `id, organization_id, patient_id, encounter_type ('outpatient'|'inpatient'|'emergency'|'teleconsult'), status ('planned'|'in_progress'|'finished'|'cancelled'), department_id, attending_doctor_id, admitted_at, discharged_at, admission_reason, admission_diagnosis_text, ward_bed, external_ref, created_at, updated_at`

**consultations**
| Column | Type | Notes |
|---|---|---|
| id | uuid PK | |
| organization_id, patient_id, doctor_id | uuid | patient required for scribe consultations |
| encounter_id | uuid NULL | auto-created outpatient encounter if none |
| status | text | `scheduled`, `in_progress`, `paused`, `completed`, `cancelled` |
| features | text[] | `translation`, `scribe` |
| doctor_language, patient_language | text | |
| started_at, ended_at | timestamptz | |
| created_at, updated_at, created_by | | |

Index `(organization_id, doctor_id, started_at DESC)`, `(organization_id, patient_id, started_at DESC)`.

**consultation_participants**: `id, organization_id, consultation_id, role ('doctor'|'patient'|'attendant'|'interpreter'|'nurse'), user_id NULL, display_label, language`

**consent_records**
| Column | Type | Notes |
|---|---|---|
| id | uuid PK | |
| organization_id | uuid | |
| patient_id | uuid NULL | NULL allowed for anonymous standalone translation |
| consultation_id / translation_session_id | uuid NULL | context |
| purpose | text | `audio_recording`, `audio_retention`, `ai_processing`, `ehr_sharing` |
| status | text | `granted`, `denied`, `withdrawn` |
| method | text | `verbal_witnessed`, `digital_signature`, `written_scanned` |
| consent_text_version | text | which notice text was shown |
| language_presented | text | notice language |
| captured_by | uuid | user |
| witness_name | text NULL | |
| granted_at, withdrawn_at, expires_at | timestamptz | |
| evidence_document_id | uuid NULL | scanned/signed form |

### 4.4 Voice: translation and transcription (Phase 2)

> **As built (Phase 2, migration `0002`):** all tables below are RLS-protected. `transcripts` also has
> `input_mode` (`voice`|`text`) and `created_by`. `translations` also has `back_translation`. Spoken output
> (TTS) is cached **encrypted in Redis for 24 h** instead of in object storage. Raw input audio is **not stored**:
> `audio_sessions` rows hold metadata only (`retained=false`). Storing audio under retention consent arrives with
> object storage in Phase 3.
>
> **Migration `0016` (ADR-0022):** `transcripts.clean_text text NULL`: the heard line with fillers and stumbles
> taken out, checked in code; `text` is never changed. `transcripts.clean_meta jsonb NULL`: `{status: cleaned |
> unchanged | kept_as_heard, reason, provider, model, is_mock, prompt_version}`. Additive.

**translation_sessions**: `id, organization_id, created_by, consultation_id NULL, patient_id NULL, doctor_language, patient_language, auto_detect bool, status ('active'|'paused'|'ended'), started_at, ended_at`. Standalone translation needs **no patient**.

**audio_sessions**: stored separately from clinical data
| Column | Type | Notes |
|---|---|---|
| id | uuid PK | |
| organization_id | uuid | |
| translation_session_id / consultation_id | uuid NULL | |
| consent_record_id | uuid NULL | required if `retained` |
| purpose | text | `translation`, `scribe`, `dictation` |
| storage_key | text NULL | NULL when not retained |
| codec, sample_rate_hz, duration_ms, size_bytes, sha256 | | |
| retained | bool NOT NULL DEFAULT false | |
| retain_until | timestamptz NULL | computed from org policy and consent |
| purged_at | timestamptz NULL | set by retention job |

**transcripts**: one row per finalized utterance segment. The ASR output is immutable.
| Column | Type | Notes |
|---|---|---|
| id | uuid PK | |
| organization_id | uuid | |
| translation_session_id / consultation_id | uuid NULL | one required (CHECK) |
| audio_session_id | uuid NULL | |
| sequence | int | ordering within the session |
| speaker_role | text | `doctor`, `patient`, `attendant`, `unknown` |
| speaker_attribution | text | `selected` (a person chose the speaker) or `language` (hands-free: inferred from the detected language; migration 0015) |
| language | text | detected or selected |
| language_confidence | real NULL | |
| text | text NOT NULL | original ASR output, **never overwritten** |
| corrected_text, corrected_by, corrected_at | | doctor correction (original kept) |
| start_ms, end_ms | int | |
| asr_confidence | real NULL | |
| word_confidences | jsonb NULL | |
| provider, model, is_mock | | |
UNIQUE `(translation_session_id, sequence)` and `(consultation_id, sequence)`.

**translations**: `id, organization_id, transcript_id, source_language, target_language, translated_text (machine, immutable), corrected_text, corrected_by, corrected_at, confidence real, confidence_band ('high'|'medium'|'low'), warnings jsonb ([{code:'numeric_mismatch'|'low_asr_confidence'|'unclear_term'|'protected_term_altered', detail}]), protected_terms jsonb, provider, model, is_mock, tts_storage_key NULL, tts_expires_at, created_at`

**translation_glossary**: `id, organization_id, term, source_language, target_language, preferred_translation, category ('drug'|'unit'|'anatomy'|'procedure'|'phrase'|'other'), status ('proposed'|'approved'), proposed_by, approved_by, created_at`

### 4.5 Clinical documents (Phase 3–4)

> **As built (Phase 3, migration `0003`):** `encounters`, `consultations`, `clinical_notes`,
> `clinical_document_versions` and `medical_documents`, all RLS-protected (19 policies in total after this
> migration). Differences from the design below:
> - `clinical_notes` names the author `author_user_id`, and adds `language`, `generation_status`
>   (`pending`|`running`|`succeeded`|`failed`) and `generation_error` for the background drafting job.
> - `clinical_document_versions` also stores the document `status` at each version. The app role has
>   **UPDATE, DELETE and TRUNCATE revoked** on it, so history cannot be rewritten even by a bug.
> - `consultations` links its capture session (`translation_session_id`) and stores `features`, both
>   languages and `reason`. `consultation_participants` and `observations` are **not built yet**.
> - `medical_documents` stores files in object storage with envelope encryption (`wrapped_key`, `sha256`,
>   `size_bytes`) and links back to the source (`source_ref_type`, `source_ref_id`, `source_version`).
> - `translation_sessions.mode` (`translate`|`transcribe`): a same-language consultation only transcribes.
> - `consent_records.consultation_id` is indexed; consent is scoped to one consultation or session.

Status for all clinical documents: `draft`, `approved`, `rejected`, `amended`, `cancelled`.

**clinical_notes**
| Column | Type | Notes |
|---|---|---|
| id | uuid PK | |
| organization_id, consultation_id, patient_id, doctor_id | uuid | |
| status | text | |
| current_version | int NOT NULL | |
| content | jsonb NOT NULL | `ScribeDraft` (see § 5) |
| ai_generated | bool | |
| ai_meta | jsonb | provider, model, prompt_version, is_mock, validation stats |
| approved_by, approved_at | | |
| rejected_by, rejected_at, rejection_reason | | |
| amends_note_id | uuid NULL | |
| pdf_document_id | uuid NULL | |

**clinical_document_versions**: immutable history for every clinical document
| Column | Type | Notes |
|---|---|---|
| id | uuid PK | |
| organization_id | uuid | |
| document_type | text | `clinical_note`, `prescription`, `discharge_summary` |
| document_id | uuid | |
| version | int | |
| content | jsonb | full snapshot |
| content_sha256 | text | |
| change_origin | text | `ai_generated`, `ai_regenerated_section`, `human_edit`, `approval`, `amendment` |
| changed_by | uuid NULL | NULL for AI jobs (`ai_meta` records the job) |
| change_summary | text | |
| created_at | timestamptz | |
UNIQUE `(document_type, document_id, version)`. Append-only (no UPDATE/DELETE grant).

> **As built (Phase 4, migrations `0004`–`0006`):**
> - `medicine_catalogue` (0004): global rows (`organization_id` NULL) plus organization-local rows. Per-command
>   RLS: tenants read global rows and their own, and can insert/update/delete only their own (not FORCEd, so the
>   owner role seeds global rows). `search_text` is GIN-trigram indexed. `drug_class` drives allergy class matching.
> - `prescriptions` (0005): the structured draft lives in `content` (JSONB: dictations, items with clarifications,
>   warnings and dose checks, instructions) instead of a `prescription_items` table, like clinical notes. CHECK
>   `approve_gate` reads the content itself: signed, ≥ 1 item, every item verified, no open clarification, every
>   hard warning acknowledged. Also `signed_by/at`, `ai_meta`, `amends_prescription_id`, `pdf_document_id`.
> - `prescription_templates` (0005, `owner_user_id` NULL = shared) and `dose_rules` (0005, global-read like the
>   catalogue, CHECK: a source citation and at least one limit; none are seeded).
> - `doctors.signature_wrapped_key`, `doctors.signature_mime` (0005): envelope-encrypted signature image.
> - `encounters.discharge_condition` (0006) and `discharge_summaries` (0006): 13-section `content`,
>   `generation_status`, `signed_by/at`, CHECK `approve_requires_signature`, `amends_id`.
> - The history Q&A adds no tables; it reads existing records for one patient.

**prescriptions**: `id, organization_id, patient_id, doctor_id, consultation_id NULL, encounter_id NULL, status, current_version, dictation_transcript_ids uuid[], diagnosis_text, general_instructions, follow_up_text, open_clarifications int NOT NULL DEFAULT 0, signed_at, signature_storage_key, approved_by, approved_at, pdf_document_id, amends_prescription_id`. CHECK: `status <> 'approved' OR open_clarifications = 0`.

**prescription_items**
| Column | Type | Notes |
|---|---|---|
| id | uuid PK | |
| organization_id, prescription_id | uuid | |
| position | smallint | |
| medicine_id | uuid NULL | catalogue match |
| medicine_name_text | text | as dictated/confirmed |
| generic_name, brand_name | text | |
| strength | text | e.g. `650 mg` |
| dosage_form | text | tablet, syrup, injection… |
| dose | text | e.g. `1 tablet` |
| route | text | oral, IV, topical… |
| frequency_code / frequency_text | text | `BD`, "twice daily" |
| duration_value / duration_unit | numeric / text | |
| quantity | numeric NULL | computed or entered |
| instructions | text | "after food" |
| as_needed | bool | |
| item_status | text | `needs_clarification`, `unverified`, `verified` |
| clarifications | jsonb | `[{field, reason, options[], resolved_at}]` |
| validation | jsonb | `{allergy:[...], dose:[...], interactions:{source, checked_at, results[]}, unavailable:[...]}` |
| provenance | text | `doctor_dictated`, `doctor_entered`, `template`, `ai_suggestion` |
| source_segment_ids | uuid[] | |

**prescription_templates**: `id, organization_id, doctor_id NULL (NULL = shared), name, items jsonb, created_at`

**medicine_catalogue**: `id, organization_id NULL (NULL = global catalogue), generic_name, brand_name, manufacturer, strength, dosage_form, route, atc_code, regulatory_schedule, synonyms text[], is_active, source, source_version`. GIN trigram on `generic_name`, `brand_name`. Seeded from a licensed or curated dataset (synthetic sample in dev).

**discharge_summaries**: `id, organization_id, encounter_id (inpatient), patient_id, doctor_id, status, current_version, content jsonb (DischargeDraft, 13 sections, each with sources[] or not_documented), voice_instruction_transcript_ids uuid[], approved_by, approved_at, pdf_document_id, amends_id`

**medical_documents**: `id, organization_id, patient_id, encounter_id NULL, consultation_id NULL, document_type ('clinical_note_pdf'|'prescription_pdf'|'discharge_pdf'|'lab_report'|'imaging_report'|'consent_form'|'upload'|'other'), title, storage_key, mime_type, size_bytes, sha256, encryption_key_id, source ('generated'|'uploaded'|'ehr'), source_ref_type, source_ref_id, source_version, uploaded_by, created_at, deleted_at`

### 4.6 EHR integration (Phase 5)

> **As built (migration `0007`):** the five tables below, all with RLS. Differences from the plan:
> `ehr_connections` adds `settings` (non-secret connector settings such as REST endpoints) and `status_reason`;
> `synchronization_jobs` adds `lease_expires_at` (crash-safe re-claim) and the index `(status, next_attempt_at)`;
> `synchronization_logs` adds `outcome`; `external_records` adds `summary` (a label, no clinical values),
> `reviewed_at`, and a unique key `(connection_id, resource_type, external_id, payload_sha256)` that makes
> re-staging the same content idempotent. `payload_enc` holds `{patient_external_id, resource}` encrypted.
> `ehr_connections` and `synchronization_jobs` are RLS-enabled but **not FORCEd**, so the SECURITY DEFINER
> functions `claim_sync_jobs(batch, lease_seconds)` and `webhook_connection_org(connection)` can work across
> tenants; both return ids only (ADR-0016). Patients are linked to an EHR through `patient_identifiers` with
> system `ehr:<connection_id>`.

**ehr_connections**: `id, organization_id, name, connector_type ('fhir_r4'|'hl7v2'|'rest'|'webhook'|'custom'), base_url, auth_type ('none'|'basic'|'bearer'|'oauth2_client_credentials'|'smart_backend_services'|'smart_app_launch'|'mtls'|'hmac'), credentials_enc bytea, capabilities jsonb (discovered: supported resources and interactions), sync_policy jsonb (per document type: manual|auto_on_approval), status ('draft'|'active'|'paused'|'error'), last_tested_at, last_test_result jsonb, created_by, created_at, updated_at`

**ehr_field_mappings**: `id, organization_id, connection_id, resource_type, direction ('inbound'|'outbound'), canonical_path, external_path, transform, transform_params jsonb, required bool, version int, is_active bool`

**synchronization_jobs** (transactional outbox)
| Column | Type | Notes |
|---|---|---|
| id | uuid PK | |
| organization_id, connection_id | uuid | |
| direction | text | `outbound`, `inbound` |
| operation | text | `create`, `update`, `read`, `search` |
| local_resource_type / local_resource_id / local_version | | e.g. `clinical_note`, id, version 3 |
| external_resource_type | text | e.g. `Composition` |
| idempotency_key | text UNIQUE | `{connection}:{type}:{id}:v{version}` |
| status | text | `pending`, `in_progress`, `succeeded`, `failed_retryable`, `failed_permanent`, `cancelled` |
| attempt_count / max_attempts | int | |
| next_attempt_at | timestamptz | indexed for the worker poll |
| external_id | text NULL | |
| last_error_code / last_error_message | text | sanitized, no PHI |
| approved_by | uuid | user whose approval authorized the sync |
| created_at, started_at, completed_at | | |

**synchronization_logs**: `id, organization_id, job_id, attempt, request_summary jsonb (no PHI), response_status, error_code, duration_ms, created_at`

**external_records**: staged inbound data: `id, organization_id, connection_id, resource_type, external_id, patient_id NULL, payload_enc, payload_sha256, fetched_at, status ('staged'|'linked'|'rejected'), reviewed_by`

### 4.7 Audit, AI usage (Phase 1)

**audit_logs**: append-only, partitioned monthly by `created_at`
`id, organization_id NULL, actor_user_id NULL, actor_type ('user'|'system'|'integration'|'ai_job'), action (e.g. 'patient.read', 'note.approve', 'audio.purge'), resource_type, resource_id, patient_id NULL, outcome ('success'|'denied'|'error'), ip inet, user_agent, request_id, metadata jsonb (IDs and field names only, never values), created_at`
Indexes: `(organization_id, created_at DESC)`, `(organization_id, patient_id, created_at DESC)` (patient access history), `(actor_user_id, created_at DESC)`.

**ai_usage_records**: partitioned monthly
`id, organization_id, user_id NULL, capability ('asr'|'langid'|'mt'|'tts'|'llm'|'extraction'), task, provider, model, language, input_units, output_units, unit_type ('audio_ms'|'chars'|'tokens'), latency_ms, estimated_cost numeric(12,6), currency, is_mock, fallback_from, outcome, resource_type, resource_id, created_at`

**ai_pricing**: admin-editable price table (no hardcoded prices): `id, provider, model, capability, unit_type, price_per_unit numeric, currency, effective_from`

### 4.8 SaaS (Phase 6)

- **plans**: `id, key, name, features jsonb, limits jsonb, price_amount numeric NULL, currency, billing_interval, is_active`. Prices are entered by admins; nothing is hardcoded.
- **subscriptions**: `id, organization_id, plan_id, status ('trialing'|'active'|'past_due'|'cancelled'), current_period_start, current_period_end, billing_provider, external_ref`
- **usage_counters**: `organization_id, period_start, metric, value`, PK on all three
- **ai_provider_settings**: per-org provider overrides: `id, organization_id, capability, language_or_task, provider, model, is_active`
- **data_deletion_requests**: `id, organization_id, patient_id, scope jsonb, reason, status ('requested'|'approved'|'executed'|'rejected'), requested_by, approved_by, executed_at, legal_hold bool`

## 5. Document content schemas (jsonb)

`ScribeDraft` (clinical_notes.content):
```json
{
  "schema_version": "1.0",
  "sections": {
    "chief_complaints": { "status": "documented", "items": [
      { "id": "it_1", "text": "Fever for 3 days", "provenance": "patient_reported",
        "source_segment_ids": ["<transcript uuid>"], "confidence": 0.92, "edited_by_doctor": false } ] },
    "history_of_present_illness": { "status": "documented", "items": [] },
    "past_medical_history": { "status": "not_documented", "items": [] },
    "medication_history": {}, "allergy_history": {}, "review_of_systems": {},
    "physical_examination": {}, "vitals": {}, "assessment": {}, "diagnosis": {},
    "investigations": {}, "treatment_plan": {}, "follow_up_instructions": {}
  },
  "ai_suggestions": [ { "id": "sg_1", "section": "investigations", "text": "Consider CBC",
                        "provenance": "ai_suggestion", "accepted": false } ]
}
```
`provenance` ∈ `patient_reported`, `doctor_observed`, `doctor_confirmed`, `ai_suggestion`.
AI suggestions are kept in a separate list and only move into a section when the doctor accepts them, which changes their provenance to `doctor_confirmed`.

`DischargeDraft`: the 13 sections from the specification. Each section is `{status, text, sources:[{type:'encounter'|'observation'|'clinical_note'|'prescription'|'transcript', id}]}`.

## 6. Retention and deletion controls

| Data | Default | Control |
|---|---|---|
| Raw audio | **Not retained** (processed in memory; `retained=false`) | `organizations.audio_retention_days` plus per-session `audio_retention` consent. A Celery beat job purges objects past `retain_until` and sets `purged_at`. |
| TTS audio | 24 h | object lifecycle rule plus `tts_expires_at` |
| Transcripts and clinical documents | Retained per org policy | Configure to meet applicable medical record retention law. Deletion only through `data_deletion_requests` with approval and legal-hold checks. |
| Audit logs | Retained (partitioned) | Old partitions archived, never edited |
| Auth sessions/tokens | Expired rows purged daily | |
| Staged external records | 30 days after link/reject | |

## 7. Migration plan by phase

| Phase | Migrations |
|---|---|
| 1 | extensions, organizations, departments, users, roles, permissions, role_permissions, user_roles, doctors, auth_sessions, auth_tokens, patients, patient_identifiers, patient_allergies, patient_conditions, patient_medications, audit_logs (+partitions), ai_usage_records (+partitions), ai_pricing, RLS policies, seed roles/permissions |
| 2 | translation_sessions, audio_sessions, transcripts, translations, translation_glossary, consent_records |
| 3 | encounters, consultations, clinical_notes, clinical_document_versions, medical_documents, translation_sessions.mode (built). consultation_participants and observations deferred. |
| 4 | medicine_catalogue (seeded by a script, not a migration), prescriptions (items in JSONB), prescription_templates, dose_rules, discharge_summaries, encounters.discharge_condition, doctor signature columns (built) |
| 5 | ehr_connections, ehr_field_mappings, synchronization_jobs, synchronization_logs, external_records |
| 6 | plans, subscriptions, usage_counters, ai_provider_settings, data_deletion_requests, MFA columns |
| 6 follow-ups | `0013` platform admin role `<app role>_platform` (grants only, ADR-0017); `0014` `patient:merge` permission for org admins; `0015` `transcripts.speaker_attribution` (hands-free, ADR-0018) |

Every migration must be reversible (`downgrade`) and reviewed by hand. Migrations that
destroy data in an existing database need explicit approval.
