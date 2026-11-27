from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text, Uuid
from sqlalchemy import text as sql_text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, TimestampMixin
from app.core.model_helpers import TenantMixin, UUIDPrimaryKey, enum_check

DOCUMENT_STATUSES = ("draft", "approved", "rejected", "amended")
GENERATION_STATUSES = ("pending", "running", "succeeded", "failed")


class ClinicalNote(UUIDPrimaryKey, TenantMixin, TimestampMixin, Base):
    """AI-assisted clinical note. Always a draft until a doctor approves it (ADR-0006)."""

    __tablename__ = "clinical_notes"
    __table_args__ = (
        enum_check("status", DOCUMENT_STATUSES),
        enum_check("generation_status", GENERATION_STATUSES),
        Index("ix_clinical_notes_org_status", "organization_id", "status"),
        Index("ix_clinical_notes_org_patient", "organization_id", "patient_id"),
    )

    consultation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("consultations.id"), nullable=False, index=True
    )
    patient_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("patients.id"), nullable=False)
    author_user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False, server_default="draft")
    current_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    content: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=sql_text("'{}'::jsonb")
    )
    language: Mapped[str] = mapped_column(String(16), nullable=False, server_default="en")
    ai_generated: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sql_text("true"))
    ai_meta: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=sql_text("'{}'::jsonb")
    )
    generation_status: Mapped[str] = mapped_column(String(10), nullable=False, server_default="pending")
    generation_error: Mapped[str | None] = mapped_column(String(300))
    approved_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rejected_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))
    rejected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rejection_reason: Mapped[str | None] = mapped_column(Text)
    amends_note_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("clinical_notes.id"))
    pdf_document_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("medical_documents.id"))
