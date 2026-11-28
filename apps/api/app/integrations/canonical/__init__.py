"""Canonical clinical model (INTEGRATION_GUIDE.md section 2).

Every connector maps to and from these models. The rest of the application never sees FHIR, HL7 or
vendor JSON.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Source = str  # "local" or "ehr:<connection_id>"
DocType = Literal["clinical_note", "prescription", "discharge_summary"]
ResourceKind = Literal["allergies", "conditions", "medications", "observations", "encounters"]
ALL_KINDS: frozenset[ResourceKind] = frozenset(
    ("allergies", "conditions", "medications", "observations", "encounters")
)


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Identifier(_Model):
    system: str = Field(min_length=1, max_length=200)
    value: str = Field(min_length=1, max_length=200)


class CanonicalPatient(_Model):
    identifiers: list[Identifier] = Field(default_factory=list)
    external_id: str | None = None  # the id in the external system, when it came from one
    given_name: str = Field(min_length=1, max_length=100)
    family_name: str | None = Field(default=None, max_length=100)
    birth_date: date | None = None
    gender: Literal["male", "female", "other", "unknown"] = "unknown"
    phone: str | None = Field(default=None, max_length=40)
    source: Source = "local"


class CanonicalPractitioner(_Model):
    name: str
    registration_number: str | None = None
    identifiers: list[Identifier] = Field(default_factory=list)


class CanonicalOrganization(_Model):
    name: str
    identifiers: list[Identifier] = Field(default_factory=list)


class CanonicalAllergy(_Model):
    external_id: str | None = None
    substance: str = Field(min_length=1, max_length=200)
    code: str | None = None
    code_system: str | None = None
    reaction: str | None = Field(default=None, max_length=300)
    severity: Literal["mild", "moderate", "severe", "unknown"] = "unknown"
    clinical_status: Literal["active", "inactive", "resolved"] = "active"
    verification_status: Literal["unconfirmed", "confirmed", "refuted", "entered-in-error"] = "unconfirmed"
    source: Source = "local"


class CanonicalCondition(_Model):
    external_id: str | None = None
    display: str = Field(min_length=1, max_length=300)
    code: str | None = None
    code_system: str | None = None
    clinical_status: Literal["active", "recurrence", "relapse", "inactive", "remission", "resolved"] = (
        "active"
    )
    onset_date: date | None = None
    source: Source = "local"


class CanonicalMedicationStatement(_Model):
    external_id: str | None = None
    name: str = Field(min_length=1, max_length=200)
    dose: str | None = None
    route: str | None = None
    frequency: str | None = None
    status: Literal["active", "completed", "stopped", "on-hold", "unknown"] = "active"
    source: Source = "local"


class CanonicalMedicationRequest(_Model):
    """One prescription item."""

    item_id: str
    name: str
    generic_name: str | None = None
    strength: str | None = None
    dosage_form: str | None = None
    route: str | None = None
    dose_value: float | None = None
    dose_unit: str | None = None
    frequency_code: str | None = None
    per_day: float | None = None
    as_needed: bool = False
    duration_value: float | None = None
    duration_unit: str | None = None
    quantity: int | None = None
    instructions: str | None = None
    directions_text: str


class CanonicalObservation(_Model):
    external_id: str | None = None
    display: str = Field(min_length=1, max_length=200)
    code: str | None = None
    code_system: str | None = None
    value_text: str | None = None
    value_quantity: float | None = None
    unit: str | None = None
    effective_at: datetime | None = None
    source: Source = "local"


class CanonicalEncounter(_Model):
    external_id: str | None = None
    encounter_type: Literal["outpatient", "inpatient", "emergency", "other"] = "outpatient"
    status: str = "unknown"
    start: datetime | None = None
    end: datetime | None = None
    reason: str | None = None
    source: Source = "local"


class CanonicalSection(_Model):
    key: str
    title: str
    lines: list[str] = Field(default_factory=list)  # empty = not documented


class CanonicalClinicalDocument(_Model):
    doc_type: DocType
    local_id: str
    version: int
    title: str
    status: Literal["approved"]  # only approved documents leave the system
    language: str = "en"
    patient: CanonicalPatient
    patient_local_id: str
    author: CanonicalPractitioner
    approved_at: datetime
    created_at: datetime
    sections: list[CanonicalSection] = Field(default_factory=list)
    medication_requests: list[CanonicalMedicationRequest] = Field(default_factory=list)
    amends_ref: str | None = None  # "<id>:v<version>" of the earlier document this one replaces
    ai_assisted: bool = False
    pdf: bytes | None = Field(default=None, exclude=True)  # never serialized into logs or webhooks


class CanonicalPatientBundle(_Model):
    patient: CanonicalPatient
    allergies: list[CanonicalAllergy] = Field(default_factory=list)
    conditions: list[CanonicalCondition] = Field(default_factory=list)
    medications: list[CanonicalMedicationStatement] = Field(default_factory=list)
    observations: list[CanonicalObservation] = Field(default_factory=list)
    encounters: list[CanonicalEncounter] = Field(default_factory=list)
    rejected: int = 0  # inbound resources dropped because they failed validation


class PatientQuery(_Model):
    identifier: Identifier | None = None
    given_name: str | None = None
    family_name: str | None = None
    birth_date: date | None = None
    limit: int = Field(default=20, ge=1, le=50)
