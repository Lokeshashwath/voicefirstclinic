from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import BigInteger, Boolean, Date, DateTime, ForeignKey, Integer, Numeric, String, Uuid, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, TimestampMixin
from app.core.model_helpers import TenantMixin, UUIDPrimaryKey, enum_check

SUBSCRIPTION_STATUSES = ("trialing", "active", "past_due", "cancelled")


class Plan(UUIDPrimaryKey, TimestampMixin, Base):
    """Platform-wide (no tenant). Features and limits are data; the price is entered by a super admin."""

    __tablename__ = "plans"

    key: Mapped[str] = mapped_column(String(40), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    features: Mapped[list[str]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    limits: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    price_amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))  # NULL until set: never invented
    currency: Mapped[str] = mapped_column(String(3), nullable=False, server_default="INR")
    billing_interval: Mapped[str] = mapped_column(String(10), nullable=False, server_default="month")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")


class Subscription(UUIDPrimaryKey, TenantMixin, TimestampMixin, Base):
    __tablename__ = "subscriptions"
    __table_args__ = (enum_check("status", SUBSCRIPTION_STATUSES),)

    plan_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("plans.id"), nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False, server_default="trialing")
    current_period_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    current_period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Per-organization overrides of the plan's limits (negotiated contracts), as data.
    limit_overrides: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    billing_provider: Mapped[str] = mapped_column(String(20), nullable=False, server_default="manual")
    external_ref: Mapped[str | None] = mapped_column(String(200))


class UsageCounter(TenantMixin, Base):
    """Monthly usage per metric, aggregated from ai_usage_records and the domain tables."""

    __tablename__ = "usage_counters"

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="RESTRICT"), primary_key=True
    )
    period_start: Mapped[date] = mapped_column(Date, primary_key=True)
    metric: Mapped[str] = mapped_column(String(40), primary_key=True)
    value: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
