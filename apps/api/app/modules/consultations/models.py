from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, Text, Uuid, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, TimestampMixin
from app.core.model_helpers import TenantMixin, UUIDPrimaryKey, enum_check

ENCOUNTER_TYPES = ("outpatient", "inpatient", "emergency", "teleconsult")
ENCOUNTER_STATUSES = ("planned", "in_progress", "finished", "cancelled")
CONSULTATION_STATUSES = ("scheduled", "in_progress", "paused", "completed", "cancelled")


class Encounter(UUIDPrimaryKey, TenantMixin, TimestampMixin, Base):
    """A clinical encounter. Outpatient encounters are created automatically for consultations."""

    __tablename__ = "encounters"
    __table_args__ = (
        enum_check("encounter_type", ENCOUNTER_TYPES),
        enum_check("status", ENCOUNTER_STATUSES),
        Index("ix_encounters_org_patient", "organization_id", "patient_id"),
    )

    patient_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("patients.id"), nullable=False)
    encounter_type: Mapped[str] = mapped_column(String(12), nullable=False, server_default="outpatient")
    status: Mapped[str] = mapped_column(String(12), nullable=False, server_default="in_progress")
    department_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("departments.id"))
    attending_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))
    admitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    discharged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    admission_reason: Mapped[str | None] = mapped_column(Text)
    admission_diagnosis_text: Mapped[str | None] = mapped_column(Text)
    ward_bed: Mapped[str | None] = mapped_column(String(60))
    discharge_condition: Mapped[str | None] = mapped_column(String(500))
    external_ref: Mapped[str | None] = mapped_column(String(120))


class Consultation(UUIDPrimaryKey, TenantMixin, TimestampMixin, Base):
    """A doctor-patient consultation. Speech is captured through a linked translation session
    (mode 'transcribe' for scribe-only, 'translate' when the languages differ)."""

    __tablename__ = "consultations"
    __table_args__ = (
        enum_check("status", CONSULTATION_STATUSES),
        Index(
            "ix_consultations_org_doctor_started",
            "organization_id",
            "doctor_user_id",
            text("started_at DESC"),
        ),
        Index(
            "ix_consultations_org_patient_started", "organization_id", "patient_id", text("started_at DESC")
        ),
    )

    patient_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("patients.id"), nullable=False)
    encounter_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("encounters.id"), nullable=False)
    doctor_user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=False)
    translation_session_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("translation_sessions.id", ondelete="SET NULL")
    )
    status: Mapped[str] = mapped_column(String(12), nullable=False, server_default="scheduled")
    features: Mapped[list[str]] = mapped_column(
        ARRAY(String(16)), nullable=False, server_default=text("'{scribe}'")
    )
    doctor_language: Mapped[str] = mapped_column(String(16), nullable=False, server_default="en")
    patient_language: Mapped[str] = mapped_column(String(16), nullable=False, server_default="en")
    reason: Mapped[str | None] = mapped_column(String(300))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))
