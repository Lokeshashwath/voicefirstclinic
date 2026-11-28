"""Discharge summary content (13 sections), LLM output and API shapes."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

# The 13 sections of the specification, in order.
SECTIONS: tuple[tuple[str, str], ...] = (
    ("patient_information", "Patient information"),
    ("admission_details", "Admission details"),
    ("discharge_details", "Discharge details"),
    ("chief_complaints", "Chief complaints"),
    ("history", "History"),
    ("admission_diagnosis", "Admission diagnosis"),
    ("investigations", "Investigations"),
    ("treatment_provided", "Treatment provided"),
    ("hospital_course", "Hospital course"),
    ("discharge_condition", "Discharge condition"),
    ("discharge_medications", "Discharge medications"),
    ("follow_up_instructions", "Follow-up instructions"),
    ("doctor_details", "Doctor details and signature"),
)
SECTION_KEYS = tuple(k for k, _ in SECTIONS)
# Filled by code from the record, never by the AI, and not editable as text.
RECORD_SECTIONS = frozenset(
    {"patient_information", "admission_details", "discharge_details", "doctor_details"}
)
AI_SECTIONS = tuple(k for k in SECTION_KEYS if k not in RECORD_SECTIONS)

SourceType = Literal["patient", "encounter", "condition", "clinical_note", "prescription", "dictation"]


class SourceRef(BaseModel):
    type: SourceType
    id: str
    label: str


class DItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    text: str
    sources: list[SourceRef] = Field(default_factory=list)
    origin: Literal["record", "ai", "doctor"] = "ai"
    edited_by_doctor: bool = False


class DSection(BaseModel):
    status: Literal["documented", "not_documented"] = "not_documented"
    items: list[DItem] = Field(default_factory=list)


class DDictation(BaseModel):
    id: str
    text: str
    input_mode: Literal["voice", "text"]
    created_at: datetime


class DischargeDraft(BaseModel):
    model_config = ConfigDict(extra="ignore")

    schema_version: Literal["1.0"] = "1.0"
    sections: dict[str, DSection] = Field(default_factory=dict)
    dictations: list[DDictation] = Field(default_factory=list)

    def normalized(self) -> DischargeDraft:
        for key in SECTION_KEYS:
            section = self.sections.setdefault(key, DSection())
            section.status = "documented" if section.items else "not_documented"
        self.sections = {k: self.sections[k] for k in SECTION_KEYS}
        return self


# --- LLM output (prompt discharge_draft/v1) -------------------------------------------------------------


class ExtractedItem(BaseModel):
    text: str = Field(description="One statement, in plain clinical English.")
    source_ids: list[str] = Field(description="IDs of the sources that state it, e.g. ['N1.3', 'D1'].")


class DischargeExtraction(BaseModel):
    chief_complaints: list[ExtractedItem] = Field(default_factory=list)
    history: list[ExtractedItem] = Field(default_factory=list)
    admission_diagnosis: list[ExtractedItem] = Field(default_factory=list)
    investigations: list[ExtractedItem] = Field(default_factory=list)
    treatment_provided: list[ExtractedItem] = Field(default_factory=list)
    hospital_course: list[ExtractedItem] = Field(default_factory=list)
    discharge_condition: list[ExtractedItem] = Field(default_factory=list)
    discharge_medications: list[ExtractedItem] = Field(default_factory=list)
    follow_up_instructions: list[ExtractedItem] = Field(default_factory=list)


# --- API ------------------------------------------------------------------------------------------------


class DischargeCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    encounter_id: uuid.UUID


class DictationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=3, max_length=4000)


class ItemEditIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str | None = None
    text: str = Field(min_length=1, max_length=2000)


class DischargeUpdate(BaseModel):
    """Doctor edits of the AI-drafted sections. Record sections are rebuilt from the record."""

    model_config = ConfigDict(extra="forbid")

    sections: dict[str, list[ItemEditIn]]
    change_summary: str | None = Field(default=None, max_length=300)


class RejectIn(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


class DischargeOut(BaseModel):
    id: uuid.UUID
    encounter_id: uuid.UUID
    patient_id: uuid.UUID
    patient_name: str
    patient_mrn: str
    status: str
    current_version: int
    content: DischargeDraft
    ai_meta: dict[str, Any] | None
    generation_status: str
    generation_error: str | None
    signed_at: datetime | None
    approved_at: datetime | None
    pdf_document_id: uuid.UUID | None
    amends_id: uuid.UUID | None
    created_at: datetime
    blockers: list[str]
