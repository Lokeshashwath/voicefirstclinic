from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.languages import Language


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ConsultationCreate(Strict):
    patient_id: uuid.UUID
    doctor_language: Language = "en"
    patient_language: Language = "en"  # the expected language (from the patient's record)
    # Detect the patient's language per turn (they may switch), as in the live translator
    auto_detect: bool = False
    reason: str | None = Field(default=None, max_length=300)


class ConsentIn(Strict):
    granted: bool
    method: Literal["verbal_witnessed", "tap_to_agree", "digital_signature", "written_scanned"] = (
        "verbal_witnessed"
    )
    language_presented: Language
    witness_name: str | None = Field(default=None, max_length=200)


class StopRequest(Strict):
    generate_note: bool = True
    # Also draft a prescription from the doctor's spoken instructions (a draft until the doctor approves it)
    draft_prescription: bool = True


class PatientBrief(BaseModel):
    id: uuid.UUID
    mrn: str
    full_name: str
    age_years: int | None
    gender: str
    date_of_birth: date | None
    preferred_language: str
    allergies: list[str]


class NoteBrief(BaseModel):
    id: uuid.UUID
    status: str
    generation_status: str
    current_version: int
    created_at: datetime


class ConsultationOut(BaseModel):
    id: uuid.UUID
    patient_id: uuid.UUID
    encounter_id: uuid.UUID
    doctor_user_id: uuid.UUID
    translation_session_id: uuid.UUID | None
    status: str
    features: list[str]
    doctor_language: str
    patient_language: str
    reason: str | None
    started_at: datetime | None
    ended_at: datetime | None
    created_at: datetime
    consent_missing: list[str] = []
    patient: PatientBrief | None = None
    notes: list[NoteBrief] = []
