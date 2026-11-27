"""Imports every ORM model so Alembic and the app see the full metadata."""

from app.ai.models import AIPricing, AIUsageRecord
from app.core.db import Base
from app.modules.audit.models import AuditLog
from app.modules.auth.models import AuthSession, AuthToken
from app.modules.consent.models import ConsentRecord
from app.modules.consultations.models import Consultation, Encounter
from app.modules.documents.models import ClinicalDocumentVersion, MedicalDocument
from app.modules.organizations.models import Department, Organization, OrgSequence
from app.modules.patients.models import (
    Patient,
    PatientAllergy,
    PatientCondition,
    PatientIdentifier,
    PatientMedication,
)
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
)

# Append-only tables: app role gets INSERT + SELECT only.
APPEND_ONLY_TABLES: tuple[str, ...] = ("audit_logs", "clinical_document_versions")

__all__ = [
    "APPEND_ONLY_TABLES",
    "RLS_TABLES",
    "AIPricing",
    "AIUsageRecord",
    "AudioSession",
    "AuditLog",
    "AuthSession",
    "AuthToken",
    "Base",
    "ClinicalDocumentVersion",
    "ClinicalNote",
    "ConsentRecord",
    "Consultation",
    "Department",
    "Doctor",
    "Encounter",
    "MedicalDocument",
    "OrgSequence",
    "Organization",
    "Patient",
    "PatientAllergy",
    "PatientCondition",
    "PatientIdentifier",
    "PatientMedication",
    "Permission",
    "Role",
    "RolePermission",
    "Transcript",
    "Translation",
    "TranslationGlossary",
    "TranslationSession",
    "User",
    "UserRole",
]
