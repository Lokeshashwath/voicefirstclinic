"""Imports every ORM model so Alembic and the app see the full metadata."""

from app.ai.models import AIPricing, AIProviderSetting, AIUsageRecord
from app.core.db import Base
from app.integrations.models import (
    EhrConnection,
    EhrFieldMapping,
    ExternalRecord,
    SynchronizationJob,
    SynchronizationLog,
)
from app.modules.admin.models import ApiClient, NotePhraseTemplate
from app.modules.audit.models import AuditLog
from app.modules.auth.models import AuthSession, AuthToken
from app.modules.billing.models import Plan, Subscription, UsageCounter
from app.modules.consent.models import ConsentRecord
from app.modules.consultations.models import Consultation, Encounter
from app.modules.discharge.models import DischargeSummary
from app.modules.documents.models import ClinicalDocumentVersion, MedicalDocument
from app.modules.medicines.models import Medicine
from app.modules.organizations.models import Department, Organization, OrgSequence
from app.modules.patients.models import (
    Patient,
    PatientAllergy,
    PatientCondition,
    PatientIdentifier,
    PatientMedication,
)
from app.modules.prescriptions.models import DoseRule, Prescription, PrescriptionTemplate
from app.modules.privacy.models import CorrectionRequest, DataDeletionRequest
from app.modules.scribe.models import ClinicalNote
from app.modules.translation.models import (
    AudioSession,
    Transcript,
    Translation,
    TranslationGlossary,
    TranslationSession,
)
from app.modules.users.models import Doctor, Permission, Role, RolePermission, User, UserRole

# Tenant tables protected by PostgreSQL row-level security (see DATABASE_SCHEMA.md § 2).
RLS_TABLES: tuple[str, ...] = (
    "departments",
    "doctors",
    "patients",
    "patient_identifiers",
    "patient_allergies",
    "patient_conditions",
    "patient_medications",
    "ai_usage_records",
    # Phase 2
    "consent_records",
    "translation_sessions",
    "audio_sessions",
    "transcripts",
    "translations",
    "translation_glossary",
    # Phase 3
    "encounters",
    "consultations",
    "clinical_notes",
    "clinical_document_versions",
    "medical_documents",
    # Phase 4. medicine_catalogue: global rows (organization_id NULL) readable by all, see GLOBAL_READ_TABLES.
    "medicine_catalogue",
    "prescriptions",
    "prescription_templates",
    "dose_rules",
    "discharge_summaries",
    # Phase 5: EHR integration. See OWNER_CLAIM_TABLES for the two that are not FORCEd.
    "ehr_connections",
    "ehr_field_mappings",
    "synchronization_jobs",
    "synchronization_logs",
    "external_records",
    # Phase 6
    "subscriptions",
    "usage_counters",
    "note_phrase_templates",
    "data_deletion_requests",
    "correction_requests",
    "ai_provider_settings",
    "api_clients",
    # roles: system roles (organization_id NULL) readable by all; custom roles by their organization only.
    "roles",
)

# RLS tables whose global rows (organization_id NULL) every tenant may read but none may write. RLS is
# enabled but not forced, so the owner role (catalogue seeder, migrations) maintains the global rows.
GLOBAL_READ_TABLES: tuple[str, ...] = ("medicine_catalogue", "dose_rules", "roles")

# RLS tables that are enabled but not FORCEd, so SECURITY DEFINER functions owned by the migration role can
# work across tenants: the sync worker's claim (``claim_sync_jobs``) and the inbound webhook lookup
# (``webhook_connection_org``). Both return ids only. The app role is still restricted by the policy.
OWNER_CLAIM_TABLES: tuple[str, ...] = ("ehr_connections", "synchronization_jobs")

# Append-only tables: app role gets INSERT + SELECT only.
APPEND_ONLY_TABLES: tuple[str, ...] = ("audit_logs", "clinical_document_versions")

__all__ = [
    "APPEND_ONLY_TABLES",
    "GLOBAL_READ_TABLES",
    "OWNER_CLAIM_TABLES",
    "RLS_TABLES",
    "AIPricing",
    "AIProviderSetting",
    "AIUsageRecord",
    "ApiClient",
    "AudioSession",
    "AuditLog",
    "AuthSession",
    "AuthToken",
    "Base",
    "ClinicalDocumentVersion",
    "ClinicalNote",
    "ConsentRecord",
    "Consultation",
    "CorrectionRequest",
    "DataDeletionRequest",
    "Department",
    "DischargeSummary",
    "Doctor",
    "DoseRule",
    "EhrConnection",
    "EhrFieldMapping",
    "Encounter",
    "ExternalRecord",
    "MedicalDocument",
    "Medicine",
    "NotePhraseTemplate",
    "OrgSequence",
    "Organization",
    "Patient",
    "PatientAllergy",
    "PatientCondition",
    "PatientIdentifier",
    "PatientMedication",
    "Permission",
    "Plan",
    "Prescription",
    "PrescriptionTemplate",
    "Role",
    "RolePermission",
    "Subscription",
    "SynchronizationJob",
    "SynchronizationLog",
    "Transcript",
    "Translation",
    "TranslationGlossary",
    "TranslationSession",
    "UsageCounter",
    "User",
    "UserRole",
]
