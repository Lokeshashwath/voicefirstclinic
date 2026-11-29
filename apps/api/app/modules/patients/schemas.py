from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator

from app.core.languages import Language

Gender = Literal["male", "female", "other", "unknown"]
IdentifierSystem = Literal["abha_number", "abha_address", "other"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Address(Strict):
    line1: str | None = Field(default=None, max_length=200)
    line2: str | None = Field(default=None, max_length=200)
    city: str | None = Field(default=None, max_length=100)
    district: str | None = Field(default=None, max_length=100)
    state: str | None = Field(default=None, max_length=100)
    pincode: str | None = Field(default=None, pattern=r"^\d{6}$")


class EmergencyContact(Strict):
    name: str = Field(min_length=1, max_length=200)
    relation: str | None = Field(default=None, max_length=60)
    phone: str = Field(min_length=6, max_length=20)


class IdentifierIn(Strict):
    system: IdentifierSystem
    value: str = Field(min_length=3, max_length=100)

    @field_validator("value")
    @classmethod
    def _no_aadhaar(cls, v: str) -> str:
        digits = "".join(ch for ch in v if ch.isdigit())
        if len(digits) == 12 and len(v.replace(" ", "").replace("-", "")) == 12:
            raise ValueError("Aadhaar numbers must not be stored. Use ABHA instead.")
        return v


PHONE_PATTERN = r"^\+?[0-9 ()\-]{6,20}$"


class PatientBase(Strict):
    given_name: str = Field(min_length=1, max_length=100)
    family_name: str | None = Field(default=None, max_length=100)
    date_of_birth: date | None = None
    age_years: int | None = Field(default=None, ge=0, le=130, description="Use when date of birth is unknown")
    gender: Gender = "unknown"
    phone: str | None = Field(default=None, pattern=PHONE_PATTERN)
    email: EmailStr | None = None
    address: Address | None = None
    preferred_language: Language = "en"
    emergency_contact: EmergencyContact | None = None
    medical_history_summary: str | None = Field(default=None, max_length=5000)

    @field_validator("date_of_birth")
    @classmethod
    def _dob_plausible(cls, v: date | None) -> date | None:
        if v is None:
            return v
        today = date.today()
        if v > today:
            raise ValueError("Date of birth cannot be in the future")
        if (today.year - v.year) > 130:
            raise ValueError("Date of birth is not plausible")
        return v


class PatientCreate(PatientBase):
    identifiers: list[IdentifierIn] = Field(default_factory=list, max_length=5)

    @model_validator(mode="after")
    def _dob_or_age(self) -> PatientCreate:
        if self.date_of_birth is not None and self.age_years is not None:
            raise ValueError("Provide either date_of_birth or age_years, not both")
        return self


class PatientUpdate(PatientBase):
    @model_validator(mode="after")
    def _dob_or_age(self) -> PatientUpdate:
        if self.date_of_birth is not None and self.age_years is not None:
            raise ValueError("Provide either date_of_birth or age_years, not both")
        return self


class IdentifierOut(BaseModel):
    system: str
    value: str


class PatientOut(BaseModel):
    id: uuid.UUID
    mrn: str
    given_name: str
    family_name: str | None
    full_name: str
    date_of_birth: date | None
    age_years: int | None
    age_is_estimated: bool
    gender: str
    phone: str | None
    email: str | None
    address: Address | None
    preferred_language: str
    emergency_contact: EmergencyContact | None
    medical_history_summary: str | None
    identifiers: list[IdentifierOut]
    created_at: datetime
    updated_at: datetime


class PatientSummary(BaseModel):
    id: uuid.UUID
    mrn: str
    full_name: str
    age_years: int | None
    gender: str
    phone_last4: str | None
    preferred_language: str
    created_at: datetime


class PatientPage(BaseModel):
    items: list[PatientSummary]
    next_cursor: str | None


class DuplicateCheckRequest(Strict):
    given_name: str = Field(min_length=1, max_length=100)
    family_name: str | None = Field(default=None, max_length=100)
    date_of_birth: date | None = None
    gender: Gender = "unknown"
    phone: str | None = Field(default=None, pattern=PHONE_PATTERN)
    identifiers: list[IdentifierIn] = Field(default_factory=list, max_length=5)
    exclude_patient_id: uuid.UUID | None = None


class DuplicateCandidate(BaseModel):
    id: uuid.UUID
    mrn: str
    full_name: str
    date_of_birth: date | None
    gender: str
    phone_last4: str | None
    score: int
    reasons: list[str]


class DuplicateCheckResult(BaseModel):
    is_likely_duplicate: bool
    candidates: list[DuplicateCandidate]


# --- clinical facts -----------------------------------------------------------------------

FactSource = Literal["patient_reported", "clinician"]


class AllergyIn(Strict):
    substance_text: str = Field(min_length=1, max_length=200)
    reaction: str | None = Field(default=None, max_length=300)
    severity: Literal["mild", "moderate", "severe", "unknown"] = "unknown"
    clinical_status: Literal["active", "inactive", "resolved"] = "active"
    verification_status: Literal["unconfirmed", "confirmed", "refuted", "entered_in_error"] = "unconfirmed"
    source: FactSource = "patient_reported"


class AllergyOut(AllergyIn):
    model_config = ConfigDict(from_attributes=True, extra="ignore")
    id: uuid.UUID
    source: str  # type: ignore[assignment]
    created_at: datetime


class ConditionIn(Strict):
    display_text: str = Field(min_length=1, max_length=300)
    code: str | None = Field(default=None, max_length=64)
    code_system: Literal["icd10", "snomed", "other"] | None = None
    clinical_status: Literal["active", "recurrence", "relapse", "inactive", "remission", "resolved"] = (
        "active"
    )
    verification_status: Literal["unconfirmed", "confirmed", "refuted", "entered_in_error"] = "confirmed"
    onset_date: date | None = None
    abatement_date: date | None = None
    source: FactSource = "clinician"


class ConditionOut(ConditionIn):
    model_config = ConfigDict(from_attributes=True, extra="ignore")
    id: uuid.UUID
    code_system: str | None  # type: ignore[assignment]
    source: str  # type: ignore[assignment]
    created_at: datetime


class MedicationIn(Strict):
    name_text: str = Field(min_length=1, max_length=200)
    dose_text: str | None = Field(default=None, max_length=100)
    route: str | None = Field(default=None, max_length=50)
    frequency_text: str | None = Field(default=None, max_length=100)
    status: Literal["active", "stopped", "completed", "unknown"] = "active"
    start_date: date | None = None
    end_date: date | None = None
    source: FactSource = "patient_reported"


class MedicationOut(MedicationIn):
    model_config = ConfigDict(from_attributes=True, extra="ignore")
    id: uuid.UUID
    source: str  # type: ignore[assignment]
    created_at: datetime


class TimelineEvent(BaseModel):
    at: datetime
    type: str
    title: str
    resource_type: str
    resource_id: uuid.UUID


class AccessHistoryEntry(BaseModel):
    at: datetime
    action: str
    outcome: str
    actor_user_id: uuid.UUID | None
    actor_name: str | None


class MergeIn(Strict):
    """Merge ``duplicate_patient_id`` into the patient in the path (the record to keep)."""

    duplicate_patient_id: uuid.UUID
    reason: str = Field(min_length=5, max_length=300)


class MergeOut(BaseModel):
    patient: PatientOut
    moved: dict[str, int]  # table name -> rows re-pointed to the kept record
