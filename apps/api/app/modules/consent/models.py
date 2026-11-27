from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, TimestampMixin
from app.core.model_helpers import TenantMixin, UUIDPrimaryKey, enum_check

CONSENT_PURPOSES = ("audio_recording", "audio_retention", "ai_processing", "ehr_sharing")
CONSENT_STATUSES = ("granted", "denied", "withdrawn")
CONSENT_METHODS = ("verbal_witnessed", "digital_signature", "written_scanned", "tap_to_agree")


class ConsentRecord(UUIDPrimaryKey, TenantMixin, TimestampMixin, Base):
    """Consent per purpose. Anonymous standalone translation ties consent to the session."""

    __tablename__ = "consent_records"
    __table_args__ = (
        enum_check("purpose", CONSENT_PURPOSES),
        enum_check("status", CONSENT_STATUSES),
        enum_check("method", CONSENT_METHODS),
        CheckConstraint(
            "patient_id IS NOT NULL OR translation_session_id IS NOT NULL OR consultation_id IS NOT NULL",
            name="has_subject",
        ),
        Index("ix_consent_records_session", "translation_session_id"),
        Index("ix_consent_records_patient", "organization_id", "patient_id"),
    )

    patient_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("patients.id", ondelete="CASCADE"))
    translation_session_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("translation_sessions.id", ondelete="CASCADE")
    )
    consultation_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("consultations.id", ondelete="CASCADE"), index=True
    )
    purpose: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False)
    method: Mapped[str] = mapped_column(String(20), nullable=False)
    consent_text_version: Mapped[str] = mapped_column(String(40), nullable=False)
    language_presented: Mapped[str] = mapped_column(String(16), nullable=False)
    captured_by: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=False)
    witness_name: Mapped[str | None] = mapped_column(String(200))
    granted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
