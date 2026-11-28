from __future__ import annotations

import uuid
from datetime import date

from sqlalchemy import (
    Boolean,
    Date,
    ForeignKey,
    Index,
    LargeBinary,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, TimestampMixin
from app.core.model_helpers import SoftDeleteMixin, TenantMixin, UUIDPrimaryKey, enum_check

GENDERS = ("male", "female", "other", "unknown")
PATIENT_SOURCES = ("local", "ehr")
IDENTIFIER_SYSTEMS = ("mrn", "abha_number", "abha_address", "other")  # plus "ehr:<connection_id>" (Phase 5)
ALLERGY_SEVERITIES = ("mild", "moderate", "severe", "unknown")
ALLERGY_CLINICAL_STATUSES = ("active", "inactive", "resolved")
VERIFICATION_STATUSES = ("unconfirmed", "confirmed", "refuted", "entered_in_error")
CONDITION_CLINICAL_STATUSES = ("active", "recurrence", "relapse", "inactive", "remission", "resolved")
MEDICATION_STATUSES = ("active", "stopped", "completed", "unknown")
FACT_SOURCES = ("patient_reported", "clinician", "prescribed", "ehr")


class Patient(UUIDPrimaryKey, TenantMixin, TimestampMixin, SoftDeleteMixin, Base):
    __tablename__ = "patients"
    __table_args__ = (
        UniqueConstraint("organization_id", "mrn", name="uq_patients_org_mrn"),
        Index("ix_patients_org_phone_hash", "organization_id", "phone_hash"),
        Index("ix_patients_org_dob", "organization_id", "date_of_birth"),
        Index(
            "ix_patients_name_trgm",
            "full_name_search",
            postgresql_using="gin",
            postgresql_ops={"full_name_search": "gin_trgm_ops"},
        ),
        enum_check("gender", GENDERS),
        enum_check("source", PATIENT_SOURCES),
    )

    mrn: Mapped[str] = mapped_column(String(32), nullable=False)
    given_name: Mapped[str] = mapped_column(String(100), nullable=False)
    family_name: Mapped[str | None] = mapped_column(String(100))
    full_name_search: Mapped[str] = mapped_column(String(220), nullable=False)
    date_of_birth: Mapped[date | None] = mapped_column(Date)
    age_reported_years: Mapped[int | None] = mapped_column(SmallInteger)
    age_reported_at: Mapped[date | None] = mapped_column(Date)
    gender: Mapped[str] = mapped_column(String(10), nullable=False, server_default="unknown")
    phone_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    phone_hash: Mapped[bytes | None] = mapped_column(LargeBinary)
    email_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    email_hash: Mapped[bytes | None] = mapped_column(LargeBinary)
    address_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    emergency_contact_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    preferred_language: Mapped[str] = mapped_column(String(16), nullable=False, server_default="en")
    medical_history_summary: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(10), nullable=False, server_default="local")
    merged_into_patient_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("patients.id"))
    # Phase 6.3: a legal hold blocks deletion requests (litigation, statutory retention).
    legal_hold: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    legal_hold_reason: Mapped[str | None] = mapped_column(String(300))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))


class PatientIdentifier(UUIDPrimaryKey, TenantMixin, TimestampMixin, Base):
    """External identifiers (ABHA, EHR ids). Aadhaar numbers are never stored."""

    __tablename__ = "patient_identifiers"
    __table_args__ = (
        UniqueConstraint(
            "organization_id", "system", "value_hash", name="uq_patient_identifiers_org_system_value"
        ),
    )

    patient_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True
    )
    system: Mapped[str] = mapped_column(String(80), nullable=False)
    value_enc: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    value_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    is_primary: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))


class _PatientFactMixin(UUIDPrimaryKey, TenantMixin, TimestampMixin, SoftDeleteMixin):
    source: Mapped[str] = mapped_column(String(20), nullable=False, server_default="clinician")
    source_document_type: Mapped[str | None] = mapped_column(String(40))
    source_document_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    recorded_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))


class PatientAllergy(_PatientFactMixin, Base):
    __tablename__ = "patient_allergies"
    __table_args__ = (
        enum_check("severity", ALLERGY_SEVERITIES),
        enum_check("clinical_status", ALLERGY_CLINICAL_STATUSES),
        enum_check("verification_status", VERIFICATION_STATUSES),
        enum_check("source", FACT_SOURCES),
    )

    patient_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True
    )
    substance_text: Mapped[str] = mapped_column(String(200), nullable=False)
    substance_code: Mapped[str | None] = mapped_column(String(64))
    code_system: Mapped[str | None] = mapped_column(String(40))
    reaction: Mapped[str | None] = mapped_column(String(300))
    severity: Mapped[str] = mapped_column(String(10), nullable=False, server_default="unknown")
    clinical_status: Mapped[str] = mapped_column(String(12), nullable=False, server_default="active")
    verification_status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="unconfirmed")


class PatientCondition(_PatientFactMixin, Base):
    __tablename__ = "patient_conditions"
    __table_args__ = (
        enum_check("clinical_status", CONDITION_CLINICAL_STATUSES),
        enum_check("verification_status", VERIFICATION_STATUSES),
        enum_check("source", FACT_SOURCES),
    )

    patient_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True
    )
    encounter_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)  # FK added in Phase 3 with encounters
    display_text: Mapped[str] = mapped_column(String(300), nullable=False)
    code: Mapped[str | None] = mapped_column(String(64))
    code_system: Mapped[str | None] = mapped_column(String(40))
    clinical_status: Mapped[str] = mapped_column(String(12), nullable=False, server_default="active")
    verification_status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="confirmed")
    onset_date: Mapped[date | None] = mapped_column(Date)
    abatement_date: Mapped[date | None] = mapped_column(Date)


class PatientMedication(_PatientFactMixin, Base):
    __tablename__ = "patient_medications"
    __table_args__ = (
        enum_check("status", MEDICATION_STATUSES),
        enum_check("source", FACT_SOURCES),
    )

    patient_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True
    )
    medicine_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)  # FK to medicine_catalogue in Phase 4
    name_text: Mapped[str] = mapped_column(String(200), nullable=False)
    dose_text: Mapped[str | None] = mapped_column(String(100))
    route: Mapped[str | None] = mapped_column(String(50))
    frequency_text: Mapped[str | None] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(10), nullable=False, server_default="active")
    start_date: Mapped[date | None] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)
    prescription_item_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)  # FK in Phase 4
