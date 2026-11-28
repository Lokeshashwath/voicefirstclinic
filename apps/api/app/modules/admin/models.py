from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, Uuid, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, TimestampMixin
from app.core.model_helpers import SoftDeleteMixin, TenantMixin, UUIDPrimaryKey


class NotePhraseTemplate(UUIDPrimaryKey, TenantMixin, TimestampMixin, SoftDeleteMixin, Base):
    """Reusable wording a doctor inserts into a note section. ``owner_user_id`` NULL = shared.

    A phrase is the doctor's own text: inserting it is a doctor edit (``doctor_confirmed``), never AI."""

    __tablename__ = "note_phrase_templates"

    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))
    section: Mapped[str] = mapped_column(String(40), nullable=False)
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    created_by: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=False)


class ApiClient(UUIDPrimaryKey, TenantMixin, TimestampMixin, Base):
    """A partner system's OAuth client (client credentials). The secret is shown once and stored hashed."""

    __tablename__ = "api_clients"

    name: Mapped[str] = mapped_column(String(120), nullable=False)
    client_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    secret_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    scopes: Mapped[list[str]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    rate_limit_per_minute: Mapped[int] = mapped_column(Integer, nullable=False, server_default="120")
    created_by: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=False)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
