"""Discharge summaries: versioned clinical documents for an inpatient admission."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, TimestampMixin
from app.core.model_helpers import TenantMixin, UUIDPrimaryKey, enum_check

DISCHARGE_STATUSES = ("draft", "approved", "rejected", "amended", "cancelled")
GENERATION_STATUSES = ("idle", "pending", "running", "succeeded", "failed")


class DischargeSummary(UUIDPrimaryKey, TenantMixin, TimestampMixin, Base):
    __tablename__ = "discharge_summaries"
    __table_args__ = (
        enum_check("status", DISCHARGE_STATUSES),
        enum_check("generation_status", GENERATION_STATUSES),
        # Approved only when signed by a doctor (the service also checks discharge details and profile).
        CheckConstraint("status <> 'approved' OR signed_at IS NOT NULL", name="approve_requires_signature"),
        Index("ix_discharge_summaries_org_patient", "organization_id", "patient_id"),
        Index("ix_discharge_summaries_encounter", "encounter_id"),
    )

    encounter_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("encounters.id"), nullable=False)
    patient_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("patients.id"), nullable=False)
    author_user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False, server_default="draft")
    current_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    content: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)  # DischargeDraft
    ai_meta: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    generation_status: Mapped[str] = mapped_column(String(10), nullable=False, server_default="idle")
    generation_error: Mapped[str | None] = mapped_column(String(500))
    signed_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))
    signed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rejected_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))
    rejected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rejection_reason: Mapped[str | None] = mapped_column(String(500))
    amends_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("discharge_summaries.id"))
    pdf_document_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("medical_documents.id"))
