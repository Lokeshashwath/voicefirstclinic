from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class RecordRef(BaseModel):
    record_id: str
    record_type: str
    title: str
    href: str | None = None
    quote: str | None = None


class SummaryItem(BaseModel):
    text: str
    sources: list[RecordRef]


class HistorySummaryOut(BaseModel):
    """Every item cites the records it comes from. Sections without records are empty, never guessed."""

    allergies: list[SummaryItem]
    current_medications: list[SummaryItem]
    diagnoses: list[SummaryItem]
    hospitalizations: list[SummaryItem]
    consultations: list[SummaryItem]
    investigations: list[SummaryItem]
    timeline: list[SummaryItem]
    records: int
    generated_at: datetime
    ai_meta: dict[str, Any] | None


class AskIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=3, max_length=500)


class Statement(BaseModel):
    text: str
    citations: list[RecordRef]


class AskOut(BaseModel):
    not_found: bool
    message: str | None = None
    statements: list[Statement]
    records_considered: int
    dropped_unverified: int
    ai_meta: dict[str, Any] | None


# LLM output for the consultations section (prompt history_summary/v1)


class ConsultationLine(BaseModel):
    text: str = Field(description="One line summarizing one consultation, only from its cited lines.")
    source_ids: list[str] = Field(description="IDs of the note lines used, e.g. ['N1.2', 'N1.5'].")


class ConsultationSummaries(BaseModel):
    consultations: list[ConsultationLine] = Field(default_factory=list)
