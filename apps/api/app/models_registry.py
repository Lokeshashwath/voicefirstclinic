"""Imports every ORM model so Alembic and the app see the full metadata."""

from app.ai.models import AIPricing, AIUsageRecord
from app.core.db import Base
from app.modules.audit.models import AuditLog
from app.modules.auth.models import AuthSession, AuthToken
from app.modules.organizations.models import Department, Organization, OrgSequence
from app.modules.patients.models import (
    Patient,
    PatientAllergy,
    PatientCondition,
    PatientIdentifier,
    PatientMedication,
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
)

# Append-only tables: app role gets INSERT + SELECT only.
APPEND_ONLY_TABLES: tuple[str, ...] = ("audit_logs",)

__all__ = [
    "APPEND_ONLY_TABLES",
    "RLS_TABLES",
    "AIPricing",
    "AIUsageRecord",
    "AuditLog",
    "AuthSession",
    "AuthToken",
    "Base",
    "Department",
    "Doctor",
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
    "User",
    "UserRole",
]
