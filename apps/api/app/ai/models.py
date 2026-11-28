"""Persistence for AI usage metering and the admin-editable price table."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, new_uuid, utcnow
from app.core.model_helpers import enum_check

CAPABILITIES = ("asr", "langid", "mt", "tts", "llm", "extraction")
UNIT_TYPES = ("audio_ms", "chars", "tokens", "requests")
OUTCOMES = ("success", "error", "fallback_success")


class AIUsageRecord(Base):
    """One row per provider call. RLS-scoped; partitioned monthly by created_at."""

    __tablename__ = "ai_usage_records"
    __table_args__ = (
        Index("ix_ai_usage_org_created", "organization_id", text("created_at DESC")),
        enum_check("capability", CAPABILITIES),
        enum_check("unit_type", UNIT_TYPES),
        enum_check("outcome", OUTCOMES),
        {"postgresql_partition_by": "RANGE (created_at)"},
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_uuid)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), primary_key=True, default=utcnow, server_default=text("now()")
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    capability: Mapped[str] = mapped_column(String(12), nullable=False)
    task: Mapped[str | None] = mapped_column(String(60))
    provider: Mapped[str] = mapped_column(String(40), nullable=False)
    model: Mapped[str | None] = mapped_column(String(80))
    language: Mapped[str | None] = mapped_column(String(16))
    input_units: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    output_units: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    unit_type: Mapped[str] = mapped_column(String(10), nullable=False, server_default="requests")
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    estimated_cost: Mapped[Decimal | None] = mapped_column(Numeric(14, 6))
    currency: Mapped[str | None] = mapped_column(String(3))
    is_mock: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    fallback_from: Mapped[str | None] = mapped_column(String(40))
    outcome: Mapped[str] = mapped_column(String(20), nullable=False, server_default="success")
    resource_type: Mapped[str | None] = mapped_column(String(60))
    resource_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)


class AIPricing(Base):
    """Admin-editable price table. Prices are data, never hardcoded."""

    __tablename__ = "ai_pricing"
    __table_args__ = (
        enum_check("capability", CAPABILITIES),
        enum_check("unit_type", UNIT_TYPES),
        Index("ix_ai_pricing_lookup", "provider", "model", "capability", text("effective_from DESC")),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_uuid)
    provider: Mapped[str] = mapped_column(String(40), nullable=False)
    model: Mapped[str] = mapped_column(String(80), nullable=False, server_default="*")
    capability: Mapped[str] = mapped_column(String(12), nullable=False)
    unit_type: Mapped[str] = mapped_column(String(10), nullable=False)
    price_per_unit: Mapped[Decimal] = mapped_column(Numeric(18, 10), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, server_default="USD")
    effective_from: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class AIProviderSetting(Base):
    """Per-organization provider override (Phase 6.4, enterprise plans). Key: a language for
    ASR/MT/TTS/LANGID, a task for LLM/EXTRACTION, or "*" for every call. Validated before saving."""

    __tablename__ = "ai_provider_settings"
    __table_args__ = (
        UniqueConstraint(
            "organization_id", "capability", "language_or_task", name="uq_ai_provider_settings_key"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_uuid)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    capability: Mapped[str] = mapped_column(String(12), nullable=False)
    language_or_task: Mapped[str] = mapped_column(String(60), nullable=False, server_default="*")
    provider: Mapped[str] = mapped_column(String(40), nullable=False)
    model: Mapped[str | None] = mapped_column(String(80))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=text("now()")
    )
