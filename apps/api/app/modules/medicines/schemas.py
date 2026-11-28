from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class MedicineOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    generic_name: str
    brand_name: str | None
    strength: str | None
    dosage_form: str
    route: str
    drug_class: str | None
    synonyms: list[str]
    source: str
    is_org_local: bool = False
    # True for the development sample: not a licensed or verified source.
    unverified_source: bool = False


class MedicineHit(MedicineOut):
    score: float
    matched_on: Literal["generic", "brand", "synonym", "fuzzy"]


class MedicineCreate(BaseModel):
    """An organization-local catalogue entry (e.g. a hospital formulary item)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    generic_name: str = Field(min_length=2, max_length=200)
    brand_name: str | None = Field(default=None, max_length=200)
    strength: str | None = Field(default=None, max_length=80)
    dosage_form: str = Field(min_length=2, max_length=40)
    route: str = Field(min_length=2, max_length=40)
    drug_class: str | None = Field(default=None, max_length=80)
    synonyms: list[str] = Field(default_factory=list, max_length=20)


class MatchResult(BaseModel):
    """How a dictated medicine name matched the catalogue. Only exact and synonym matches are trusted;
    fuzzy candidates must be confirmed by the doctor (they become a clarification)."""

    kind: Literal["exact", "synonym", "fuzzy", "none"]
    candidates: list[MedicineHit]
