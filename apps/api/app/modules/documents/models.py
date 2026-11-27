from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy import text as sql_text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, utcnow
from app.core.model_helpers import SoftDeleteMixin, TenantMixin, UUIDPrimaryKey, enum_check

CLINICAL_DOCUMENT_TYPES = ("clinical_note", "prescription", "discharge_summary")
CHANGE_ORIGINS = (
    "ai_generated",
    "ai_regenerated_section",
    "human_edit",
    "approval",
    "rejection",
    "amendment",
)
MEDICAL_DOCUMENT_TYPES = (
    "clinical_note_pdf",
    "prescription_pdf",
    "discharge_pdf",
    "lab_report",
    "imaging_report",
    "consent_form",
    "upload",
    "other",
)
DOCUMENT_SOURCES = ("generated", "uploaded", "ehr")


class ClinicalDocumentVersion(UUIDPrimaryKey, TenantMixin, Base):
    """Immutable snapshot of every saved version of a clinical document (append-only, ADR-0006)."""

    __tablename__ = "clinical_document_versions"
    __table_args__ = (
        UniqueConstraint(
            "document_type", "document_id", "version", name="uq_clinical_document_versions_doc_version"
        ),
        enum_check("document_type", CLINICAL_DOCUMENT_TYPES),
        enum_check("change_origin", CHANGE_ORIGINS),
    )

    document_type: Mapped[str] = mapped_column(String(20), nullable=False)
    document_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False)
    content: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    change_origin: Mapped[str] = mapped_column(String(24), nullable=False)
    changed_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))
    change_summary: Mapped[str | None] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=sql_text("now()")
    )


class MedicalDocument(UUIDPrimaryKey, TenantMixin, SoftDeleteMixin, Base):
    """A stored file (PDF, upload). Content lives encrypted in object storage (ADR-0012)."""

    __tablename__ = "medical_documents"
    __table_args__ = (
        enum_check("document_type", MEDICAL_DOCUMENT_TYPES),
        enum_check("source", DOCUMENT_SOURCES),
        Index("ix_medical_documents_org_patient", "organization_id", "patient_id"),
    )

    patient_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("patients.id"), nullable=False)
    encounter_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("encounters.id"))
    consultation_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("consultations.id"))
    document_type: Mapped[str] = mapped_column(String(20), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(500), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(100), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    wrapped_key: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    source: Mapped[str] = mapped_column(String(10), nullable=False, server_default="generated")
    source_ref_type: Mapped[str | None] = mapped_column(String(30))
    source_ref_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    source_version: Mapped[int | None] = mapped_column(Integer)
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=sql_text("now()")
    )
