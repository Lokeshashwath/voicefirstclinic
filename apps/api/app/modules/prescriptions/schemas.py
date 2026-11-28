"""Prescription document content, LLM output schema and API shapes."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

ItemStatus = Literal["needs_clarification", "unverified", "verified"]
Provenance = Literal["doctor_dictated", "doctor_entered", "template"]
FieldSource = Literal["dictation", "catalogue", "doctor", "template"]

# Fields of an item the doctor may edit, and that clarification options may set.
EDITABLE_FIELDS = (
    "medicine_name_text",
    "medicine_id",
    "generic_name",
    "brand_name",
    "strength",
    "dosage_form",
    "route",
    "dose_value",
    "dose_unit",
    "frequency_code",
    "frequency_text",
    "per_day",
    "as_needed",
    "duration_value",
    "duration_unit",
    "instructions",
)


class Option(BaseModel):
    label: str
    patch: dict[str, Any] = Field(default_factory=dict)


class Clarification(BaseModel):
    id: str
    field: str
    code: str  # missing_strength, fuzzy_match, sound_alike, conflicting_instructions, ...
    message: str
    options: list[Option] = Field(default_factory=list)
    key: str = ""  # identifies the question, so a resolved one is not asked again after an edit
    status: Literal["open", "resolved"] = "open"
    resolution_label: str | None = None
    resolved_by: str | None = None
    resolved_at: datetime | None = None


class RxWarning(BaseModel):
    id: str
    code: str  # allergy, dose_exceeds_single, dose_exceeds_daily, interaction
    severity: Literal["hard", "info"]
    message: str
    detail: str | None = None
    source: str | None = None
    key: str = ""
    acknowledged: bool = False
    override_reason: str | None = None
    acknowledged_by: str | None = None
    acknowledged_at: datetime | None = None


class DoseCheck(BaseModel):
    status: Literal["within_limits", "exceeds", "no_rule", "not_computable"]
    message: str
    source: str | None = None


class RxItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    position: int = 0
    medicine_name_text: str  # the doctor's words, preserved
    medicine_id: str | None = None
    generic_name: str | None = None
    brand_name: str | None = None
    strength: str | None = None
    dosage_form: str | None = None
    route: str | None = None
    dose_value: float | None = None
    dose_unit: str | None = None
    frequency_code: str | None = None
    frequency_text: str | None = None
    per_day: float | None = None
    as_needed: bool = False
    duration_value: float | None = None
    duration_unit: str | None = None  # days | weeks | months | ongoing
    quantity: int | None = None
    instructions: str | None = None  # after food / before food / with food
    item_status: ItemStatus = "needs_clarification"
    provenance: Provenance = "doctor_dictated"
    field_sources: dict[str, FieldSource] = Field(default_factory=dict)
    source_dictation_ids: list[str] = Field(default_factory=list)
    source_quote: str | None = None
    catalogue_unverified: bool = False  # matched the development sample, not a licensed source
    clarifications: list[Clarification] = Field(default_factory=list)
    warnings: list[RxWarning] = Field(default_factory=list)
    dose_check: DoseCheck | None = None
    checked_at: datetime | None = None

    @property
    def open_clarifications(self) -> list[Clarification]:
        return [c for c in self.clarifications if c.status == "open"]


class Dictation(BaseModel):
    id: str
    text: str
    language: str
    input_mode: Literal["voice", "text"]
    asr_provider: str | None = None
    asr_model: str | None = None
    asr_confidence: float | None = None
    is_mock: bool = False
    created_at: datetime


class InteractionCheck(BaseModel):
    status: Literal["unavailable", "checked"]
    message: str
    source: str | None = None
    results: list[dict[str, Any]] = Field(default_factory=list)
    checked_at: datetime | None = None


class RxContent(BaseModel):
    model_config = ConfigDict(extra="ignore")

    schema_version: Literal["1.0"] = "1.0"
    dictations: list[Dictation] = Field(default_factory=list)
    items: list[RxItem] = Field(default_factory=list)
    diagnosis_text: str | None = None
    general_instructions: str | None = None
    follow_up_text: str | None = None
    interaction_check: InteractionCheck | None = None


# --- LLM output (prompt rx_parse/v1): the doctor's words only; code derives the structure ------------


class RxParsedItem(BaseModel):
    medicine_name_text: str = Field(description="The medicine exactly as the doctor said it.")
    strength_text: str | None = Field(default=None, description="Exact words for the strength, or null.")
    dose_text: str | None = Field(default=None, description="Exact words for the amount per dose, or null.")
    route_text: str | None = Field(default=None, description="Exact words for the route, or null.")
    frequency_text: str | None = Field(default=None, description="Exact words for how often, or null.")
    duration_text: str | None = Field(default=None, description="Exact words for how long, or null.")
    instructions_text: str | None = Field(default=None, description="e.g. 'after food', or null.")
    source_quote: str = Field(description="The part of the dictation this item comes from, verbatim.")


class RxParse(BaseModel):
    items: list[RxParsedItem] = Field(default_factory=list)
    diagnosis_text: str | None = None
    general_instructions: str | None = None
    follow_up_text: str | None = None


# --- API ------------------------------------------------------------------------------------------------


class RxCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    patient_id: uuid.UUID
    consultation_id: uuid.UUID | None = None
    encounter_id: uuid.UUID | None = None


class DictationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=3, max_length=4000)
    language: str = "en"


class ItemEdit(BaseModel):
    """A doctor's edit of one item (only the fields sent change). Editing resets verification."""

    model_config = ConfigDict(extra="forbid")

    id: str | None = None  # None = new item entered by the doctor
    medicine_name_text: str | None = None
    medicine_id: str | None = None
    strength: str | None = None
    dosage_form: str | None = None
    route: str | None = None
    dose_value: float | None = None
    dose_unit: str | None = None
    frequency_text: str | None = None
    duration_value: float | None = None
    duration_unit: str | None = None
    instructions: str | None = None
    delete: bool = False


class RxUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[ItemEdit] = Field(default_factory=list)
    diagnosis_text: str | None = None
    general_instructions: str | None = None
    follow_up_text: str | None = None
    change_summary: str | None = Field(default=None, max_length=300)


class ResolveIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    option_index: int = Field(ge=0)


class AcknowledgeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=5, max_length=500)


class RejectIn(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


class RxSummary(BaseModel):
    items: int
    open_clarifications: int
    unverified_items: int
    unacknowledged_hard_warnings: int
    blockers: list[str]
    can_approve: bool


class RxOut(BaseModel):
    id: uuid.UUID
    patient_id: uuid.UUID
    patient_name: str
    patient_mrn: str
    consultation_id: uuid.UUID | None
    encounter_id: uuid.UUID | None
    status: str
    current_version: int
    content: RxContent
    ai_meta: dict[str, Any] | None
    signed_at: datetime | None
    approved_at: datetime | None
    approved_by: uuid.UUID | None
    pdf_document_id: uuid.UUID | None
    amends_prescription_id: uuid.UUID | None
    created_at: datetime
    summary: RxSummary


class TemplateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=2, max_length=120)
    prescription_id: uuid.UUID
    shared: bool = False


class TemplateOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    owner_user_id: uuid.UUID | None
    items: list[dict[str, Any]]
    created_at: datetime
