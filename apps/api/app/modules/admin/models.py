from __future__ import annotations

import uuid

from sqlalchemy import ForeignKey, String, Text, Uuid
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
