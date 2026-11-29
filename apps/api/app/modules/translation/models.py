"""Live translation data (Phase 2). Originals are immutable; corrections live beside them."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy import text as sql_text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, TimestampMixin, utcnow
from app.core.model_helpers import TenantMixin, UUIDPrimaryKey, enum_check

SESSION_STATUSES = ("active", "paused", "ended")
SESSION_MODES = ("translate", "transcribe")
SPEAKER_ROLES = ("doctor", "patient", "attendant", "unknown")
SPEAKER_ATTRIBUTIONS = ("selected", "language")
INPUT_MODES = ("voice", "text")
CONFIDENCE_BANDS = ("high", "medium", "low")
GLOSSARY_CATEGORIES = ("drug", "unit", "anatomy", "procedure", "phrase", "other")
GLOSSARY_STATUSES = ("proposed", "approved")


class TranslationSession(UUIDPrimaryKey, TenantMixin, TimestampMixin, Base):
    """A doctor-patient conversation. Works without a registered patient (standalone mode)."""

    __tablename__ = "translation_sessions"
    __table_args__ = (enum_check("status", SESSION_STATUSES), enum_check("mode", SESSION_MODES))

    created_by: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=False)
    patient_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("patients.id", ondelete="SET NULL"))
    consultation_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("consultations.id", use_alter=True)
    )
    # 'transcribe' = scribe-only capture (no translation or speech output)
    mode: Mapped[str] = mapped_column(String(10), nullable=False, server_default="translate")
    title: Mapped[str | None] = mapped_column(String(120))
    doctor_language: Mapped[str] = mapped_column(String(16), nullable=False)
    patient_language: Mapped[str | None] = mapped_column(String(16))  # NULL = auto-detect each turn
    auto_detect: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sql_text("false"))
    status: Mapped[str] = mapped_column(String(10), nullable=False, server_default="active")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    turn_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")


class AudioSession(UUIDPrimaryKey, TenantMixin, TimestampMixin, Base):
    """Metadata about captured audio. Audio itself is NOT retained by default (ADR-0005)."""

    __tablename__ = "audio_sessions"

    translation_session_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("translation_sessions.id", ondelete="CASCADE")
    )
    consultation_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    consent_record_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("consent_records.id"))
    purpose: Mapped[str] = mapped_column(String(12), nullable=False, server_default="translation")
    storage_key: Mapped[str | None] = mapped_column(String(500))
    codec: Mapped[str] = mapped_column(String(20), nullable=False, server_default="pcm16")
    sample_rate_hz: Mapped[int] = mapped_column(Integer, nullable=False, server_default="16000")
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    retained: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sql_text("false"))
    retain_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    purged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Transcript(UUIDPrimaryKey, TenantMixin, Base):
    """One finalized utterance. ``text`` is the original recognition output and is never overwritten."""

    __tablename__ = "transcripts"
    __table_args__ = (
        UniqueConstraint("translation_session_id", "sequence", name="uq_transcripts_session_sequence"),
        enum_check("speaker_role", SPEAKER_ROLES),
        enum_check("input_mode", INPUT_MODES),
        enum_check("speaker_attribution", SPEAKER_ATTRIBUTIONS),
    )

    translation_session_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("translation_sessions.id", ondelete="CASCADE"), index=True
    )
    consultation_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    audio_session_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("audio_sessions.id"))
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    speaker_role: Mapped[str] = mapped_column(String(10), nullable=False)
    # "selected": a person pressed Doctor/Patient speaking. "language": hands-free mode inferred the speaker
    # from the detected language (doctor's language -> doctor). Shown in the transcript; review it.
    speaker_attribution: Mapped[str] = mapped_column(String(10), nullable=False, server_default="selected")
    input_mode: Mapped[str] = mapped_column(String(5), nullable=False, server_default="voice")
    language: Mapped[str] = mapped_column(String(16), nullable=False)
    language_confidence: Mapped[float | None] = mapped_column(Float)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    corrected_text: Mapped[str | None] = mapped_column(Text)
    # The heard line with fillers and stumbles taken out (tidy.py; checked in code). Null: shown as heard.
    clean_text: Mapped[str | None] = mapped_column(Text)
    # status (cleaned | unchanged | kept_as_heard), reason, provider, model, is_mock, prompt_version
    clean_meta: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    corrected_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))
    corrected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    start_ms: Mapped[int | None] = mapped_column(Integer)
    end_ms: Mapped[int | None] = mapped_column(Integer)
    asr_confidence: Mapped[float | None] = mapped_column(Float)
    word_confidences: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    provider: Mapped[str | None] = mapped_column(String(40))
    model: Mapped[str | None] = mapped_column(String(80))
    is_mock: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sql_text("false"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=sql_text("now()")
    )

    @property
    def effective_text(self) -> str:
        return self.corrected_text or self.text


class Translation(UUIDPrimaryKey, TenantMixin, Base):
    """Machine translation of one transcript. ``translated_text`` is immutable; doctors correct beside it."""

    __tablename__ = "translations"
    __table_args__ = (enum_check("confidence_band", CONFIDENCE_BANDS),)

    transcript_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("transcripts.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    source_language: Mapped[str] = mapped_column(String(16), nullable=False)
    target_language: Mapped[str] = mapped_column(String(16), nullable=False)
    translated_text: Mapped[str] = mapped_column(Text, nullable=False)
    corrected_text: Mapped[str | None] = mapped_column(Text)
    corrected_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))
    corrected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    back_translation: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[float | None] = mapped_column(Float)
    confidence_band: Mapped[str] = mapped_column(String(6), nullable=False)
    warnings: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, server_default=sql_text("'[]'::jsonb")
    )
    protected_terms: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, server_default=sql_text("'[]'::jsonb")
    )
    provider: Mapped[str | None] = mapped_column(String(40))
    model: Mapped[str | None] = mapped_column(String(80))
    is_mock: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sql_text("false"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=sql_text("now()")
    )

    @property
    def effective_text(self) -> str:
        return self.corrected_text or self.translated_text


class TranslationGlossary(UUIDPrimaryKey, TenantMixin, TimestampMixin, Base):
    __tablename__ = "translation_glossary"
    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "term",
            "source_language",
            "target_language",
            name="uq_translation_glossary_term",
        ),
        enum_check("category", GLOSSARY_CATEGORIES),
        enum_check("status", GLOSSARY_STATUSES),
    )

    term: Mapped[str] = mapped_column(String(200), nullable=False)
    source_language: Mapped[str] = mapped_column(String(16), nullable=False)
    target_language: Mapped[str] = mapped_column(String(16), nullable=False)
    preferred_translation: Mapped[str] = mapped_column(String(300), nullable=False)
    category: Mapped[str] = mapped_column(String(10), nullable=False, server_default="other")
    status: Mapped[str] = mapped_column(String(10), nullable=False, server_default="proposed")
    proposed_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))
    approved_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))
