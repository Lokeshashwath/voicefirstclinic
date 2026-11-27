"""Clinical note structure (DATABASE_SCHEMA.md § 5) and the LLM extraction contract."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal, cast

from pydantic import BaseModel, ConfigDict, Field

SECTIONS: list[tuple[str, str]] = [
    ("chief_complaints", "Chief complaints"),
    ("history_of_present_illness", "History of present illness"),
    ("past_medical_history", "Past medical history"),
    ("medication_history", "Medication history"),
    ("allergy_history", "Allergy history"),
    ("review_of_systems", "Review of systems"),
    ("physical_examination", "Physical examination"),
    ("vitals", "Vitals"),
    ("assessment", "Assessment"),
    ("diagnosis", "Diagnosis"),
    ("investigations", "Investigations"),
    ("treatment_plan", "Treatment plan"),
    ("follow_up_instructions", "Follow-up instructions"),
]
SECTION_KEYS = [k for k, _ in SECTIONS]
SectionKey = Literal[
    "chief_complaints",
    "history_of_present_illness",
    "past_medical_history",
    "medication_history",
    "allergy_history",
    "review_of_systems",
    "physical_examination",
    "vitals",
    "assessment",
    "diagnosis",
    "investigations",
    "treatment_plan",
    "follow_up_instructions",
]
# Clinical judgements: only a doctor can put content here (otherwise it becomes an AI suggestion).
DOCTOR_ONLY_SECTIONS = frozenset({"assessment", "diagnosis", "treatment_plan"})

Provenance = Literal["patient_reported", "doctor_observed", "doctor_confirmed", "ai_suggestion"]


# --- stored note content ---------------------------------------------------------------------------


class NoteItem(BaseModel):
    id: str = Field(default_factory=lambda: f"it_{uuid.uuid4().hex[:10]}")
    text: str = Field(min_length=1, max_length=2000)
    provenance: Provenance
    source_segment_ids: list[str] = Field(default_factory=list)
    ai_generated: bool = True
    edited_by_doctor: bool = False


class NoteSection(BaseModel):
    status: Literal["documented", "not_documented"] = "not_documented"
    items: list[NoteItem] = Field(default_factory=list)


class Suggestion(BaseModel):
    id: str = Field(default_factory=lambda: f"sg_{uuid.uuid4().hex[:10]}")
    section: SectionKey
    text: str = Field(min_length=1, max_length=2000)
    rationale: str | None = Field(default=None, max_length=1000)
    source_segment_ids: list[str] = Field(default_factory=list)
    state: Literal["pending", "accepted", "dismissed"] = "pending"


def _empty_sections() -> dict[SectionKey, NoteSection]:
    return {cast(SectionKey, k): NoteSection() for k in SECTION_KEYS}


class ScribeDraft(BaseModel):
    schema_version: Literal["1.0"] = "1.0"
    sections: dict[SectionKey, NoteSection] = Field(default_factory=lambda: _empty_sections())
    ai_suggestions: list[Suggestion] = Field(default_factory=list)

    def normalized(self) -> ScribeDraft:
        """Every section present; status follows content (empty -> not documented)."""
        for key in SECTION_KEYS:
            section = self.sections.setdefault(cast(SectionKey, key), NoteSection())
            section.status = "documented" if section.items else "not_documented"
        return self


# --- LLM extraction contract (flat, strict) -------------------------------------------------------------


class ExtractedItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    section: SectionKey
    text: str = Field(
        description="Concise clinical statement in the documentation language, using only facts said"
    )
    provenance: Literal["patient_reported", "doctor_observed", "doctor_confirmed"]
    source_segment_ids: list[str] = Field(description="IDs of the transcript segments that state this fact")


class ExtractedSuggestion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    section: SectionKey
    text: str
    rationale: str
    source_segment_ids: list[str]


class ScribeExtraction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[ExtractedItem]
    suggestions: list[ExtractedSuggestion]


# --- API --------------------------------------------------------------------------------------------------


class NoteOut(BaseModel):
    id: uuid.UUID
    consultation_id: uuid.UUID
    patient_id: uuid.UUID
    status: str
    current_version: int
    language: str
    content: ScribeDraft
    ai_generated: bool
    ai_meta: dict[str, object]
    generation_status: str
    generation_error: str | None
    approved_by: uuid.UUID | None
    approved_at: datetime | None
    rejection_reason: str | None
    amends_note_id: uuid.UUID | None
    pdf_document_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class NoteUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: ScribeDraft
    change_summary: str | None = Field(default=None, max_length=300)


class GenerateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    consultation_id: uuid.UUID


class RejectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(min_length=3, max_length=1000)


class VersionOut(BaseModel):
    version: int
    status: str
    change_origin: str
    changed_by: uuid.UUID | None
    change_summary: str | None
    content_sha256: str
    created_at: datetime
    content: ScribeDraft | None = None
