from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, String, Text, Uuid, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, TimestampMixin
from app.core.model_helpers import TenantMixin, UUIDPrimaryKey, enum_check

DELETION_STATUSES = ("requested", "executed", "rejected")
CORRECTION_STATUSES = ("open", "corrected", "declined")


class DataDeletionRequest(UUIDPrimaryKey, TenantMixin, TimestampMixin, Base):
    """Request -> second administrator approves -> legal-hold check -> executed -> certificate."""

    __tablename__ = "data_deletion_requests"
    __table_args__ = (enum_check("status", DELETION_STATUSES),)

    patient_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("patients.id"), nullable=False, index=True)
    # {"audio": bool, "transcripts": bool, "documents": bool, "identity": bool}
    scope: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False, server_default="requested")
    requested_by: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=False)
    approved_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    legal_hold: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    rejection_reason: Mapped[str | None] = mapped_column(String(500))
    certificate: Mapped[dict[str, Any] | None] = mapped_column(JSONB)


class CorrectionRequest(UUIDPrimaryKey, TenantMixin, TimestampMixin, Base):
    """A data principal's request to correct their record (DPDP Act). Resolved by staff, with a response."""

    __tablename__ = "correction_requests"
    __table_args__ = (enum_check("status", CORRECTION_STATUSES),)

    patient_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("patients.id"), nullable=False, index=True)
    details: Mapped[str] = mapped_column(Text, nullable=False)
    received_via: Mapped[str] = mapped_column(String(20), nullable=False, server_default="in_person")
    status: Mapped[str] = mapped_column(String(10), nullable=False, server_default="open")
    logged_by: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=False)
    resolved_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    response: Mapped[str | None] = mapped_column(Text)
