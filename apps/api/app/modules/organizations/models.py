from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import BigInteger, ForeignKey, Integer, String, Uuid, text
from sqlalchemy.dialects.postgresql import CITEXT, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, TimestampMixin
from app.core.model_helpers import SoftDeleteMixin, TenantMixin, UUIDPrimaryKey, enum_check

ORG_TYPES = ("individual", "clinic", "hospital", "enterprise")
OPERATING_MODES = ("standalone", "integrated", "hybrid")
ORG_STATUSES = ("active", "suspended", "closed")


class Organization(UUIDPrimaryKey, TimestampMixin, SoftDeleteMixin, Base):
    """Tenant root. Not RLS-scoped (identity layer); access is restricted in the service layer."""

    __tablename__ = "organizations"
    __table_args__ = (
        enum_check("org_type", ORG_TYPES),
        enum_check("operating_mode", OPERATING_MODES),
        enum_check("status", ORG_STATUSES),
    )

    name: Mapped[str] = mapped_column(String(200), nullable=False)
    slug: Mapped[str] = mapped_column(CITEXT, nullable=False, unique=True)
    org_type: Mapped[str] = mapped_column(String(20), nullable=False, server_default="individual")
    operating_mode: Mapped[str] = mapped_column(String(20), nullable=False, server_default="standalone")
    country_code: Mapped[str] = mapped_column(String(2), nullable=False, server_default="IN")
    timezone: Mapped[str] = mapped_column(String(64), nullable=False, server_default="Asia/Kolkata")
    default_language: Mapped[str] = mapped_column(String(16), nullable=False, server_default="en")
    audio_retention_days: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    settings: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="active")


class Department(UUIDPrimaryKey, TenantMixin, TimestampMixin, SoftDeleteMixin, Base):
    """Created in Phase 1 as an FK target; managed from Phase 6."""

    __tablename__ = "departments"

    name: Mapped[str] = mapped_column(String(200), nullable=False)
    code: Mapped[str | None] = mapped_column(String(50))
    parent_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("departments.id"))


class OrgSequence(Base):
    """Per-organization counters (e.g. MRN numbers). Incremented atomically with UPSERT."""

    __tablename__ = "org_sequences"

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), primary_key=True
    )
    name: Mapped[str] = mapped_column(String(50), primary_key=True)
    last_value: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
