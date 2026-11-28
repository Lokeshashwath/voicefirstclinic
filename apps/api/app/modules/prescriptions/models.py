"""Prescriptions (versioned clinical documents), templates and dose rules."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, TimestampMixin
from app.core.model_helpers import TenantMixin, UUIDPrimaryKey, enum_check

RX_STATUSES = ("draft", "approved", "rejected", "amended", "cancelled")

# The approval gate, enforced by the database on the document content itself (no counters to drift):
# signed, at least one item, every item verified, no open clarification, every hard warning acknowledged.
APPROVE_GATE = (
    "status <> 'approved' OR ("
    "signed_at IS NOT NULL "
    "AND jsonb_array_length(content -> 'items') > 0 "
    "AND NOT jsonb_path_exists(content, '$.items[*] ? (@.item_status != \"verified\")') "
    "AND NOT jsonb_path_exists(content, '$.items[*].clarifications[*] ? (@.status == \"open\")') "
    "AND NOT jsonb_path_exists("
    "content, '$.items[*].warnings[*] ? (@.severity == \"hard\" && @.acknowledged != true)')"
    ")"
)


class Prescription(UUIDPrimaryKey, TenantMixin, TimestampMixin, Base):
    __tablename__ = "prescriptions"
    __table_args__ = (
        enum_check("status", RX_STATUSES),
        CheckConstraint(APPROVE_GATE, name="approve_gate"),
        Index("ix_prescriptions_org_patient", "organization_id", "patient_id"),
        Index("ix_prescriptions_org_status", "organization_id", "status"),
    )

    patient_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("patients.id"), nullable=False)
    author_user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=False)
    consultation_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("consultations.id"))
    encounter_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("encounters.id"))
    status: Mapped[str] = mapped_column(String(10), nullable=False, server_default="draft")
    current_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    # RxContent (schemas.py): dictations, items with clarifications and warnings, instructions.
    content: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    ai_meta: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    signed_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))
    signed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rejected_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))
    rejected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rejection_reason: Mapped[str | None] = mapped_column(String(500))
    amends_prescription_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("prescriptions.id"))
    pdf_document_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("medical_documents.id"))


class PrescriptionTemplate(UUIDPrimaryKey, TenantMixin, TimestampMixin, Base):
    """Saved item lists. Applying one adds items as `unverified`, never `verified`."""

    __tablename__ = "prescription_templates"

    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))  # NULL = shared
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    items: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)


class DoseRule(UUIDPrimaryKey, TimestampMixin, Base):
    """Maximum-dose rules per generic and age band. Every rule must cite its source.

    Global rows (organization_id NULL) are read-only to the app, like the medicine catalogue. None are
    shipped: without a sourced rule the prescription shows "No dose rule available", never "OK".
    """

    __tablename__ = "dose_rules"
    __table_args__ = (
        CheckConstraint("length(trim(source_citation)) > 0", name="source_required"),
        CheckConstraint(
            "max_single_dose_mg IS NOT NULL OR max_daily_dose_mg IS NOT NULL", name="has_a_limit"
        ),
        Index("ix_dose_rules_generic", "generic_name"),
    )

    organization_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="RESTRICT"), index=True
    )
    generic_name: Mapped[str] = mapped_column(String(200), nullable=False)
    route: Mapped[str | None] = mapped_column(String(40))
    age_min_years: Mapped[float | None] = mapped_column(Float)
    age_max_years: Mapped[float | None] = mapped_column(Float)
    max_single_dose_mg: Mapped[float | None] = mapped_column(Float)
    max_daily_dose_mg: Mapped[float | None] = mapped_column(Float)
    source_citation: Mapped[str] = mapped_column(Text, nullable=False)
    source_version: Mapped[str | None] = mapped_column(String(40))
