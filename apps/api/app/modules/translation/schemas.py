from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core.languages import Language

SpeakerRole = Literal["doctor", "patient"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SessionCreate(Strict):
    doctor_language: Language = "en"
    patient_language: Language | None = Field(
        default=None, description="null = auto-detect each patient turn"
    )
    patient_id: uuid.UUID | None = None
    title: str | None = Field(default=None, max_length=120)

    @property
    def auto_detect(self) -> bool:
        return self.patient_language is None


class SessionUpdate(Strict):
    doctor_language: Language | None = None
    patient_language: Language | None = None
    auto_detect: bool | None = None


class SessionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str | None
    patient_id: uuid.UUID | None
    # translate: live translation; transcribe: same language, recorded for documentation only
    mode: str = "translate"
    doctor_language: str
    patient_language: str | None
    auto_detect: bool
    status: str
    turn_count: int
    started_at: datetime
    ended_at: datetime | None
    consent_missing: list[str] = []


class ConsentRequest(Strict):
    granted: bool
    method: Literal["verbal_witnessed", "tap_to_agree", "digital_signature", "written_scanned"] = (
        "verbal_witnessed"
    )
    language_presented: Language
    witness_name: str | None = Field(default=None, max_length=200)


class ConsentNotice(BaseModel):
    language: str
    version: str
    text: str
    reviewed: bool


class TextTurnRequest(Strict):
    speaker_role: SpeakerRole | Literal["auto"]
    text: str = Field(min_length=1, max_length=2000)
    language: Language | None = None


class Warning(BaseModel):
    code: str
    severity: str
    message: str
    detail: str | None = None


class ProtectedTerm(BaseModel):
    kind: str
    text: str


class MedicineCheck(BaseModel):
    """A word heard close to a known medicine name; the doctor confirms which was meant (never changed)."""

    heard: str
    known: str


class TranscriptOut(BaseModel):
    id: uuid.UUID
    sequence: int
    speaker_role: str
    speaker_attribution: str = "selected"
    input_mode: str
    language: str
    language_confidence: float | None
    text: str
    corrected_text: str | None
    asr_confidence: float | None
    duration_ms: int | None
    provider: str | None
    is_mock: bool
    created_at: datetime
    medicine_checks: list[MedicineCheck] = []
    clean_text: str | None = None  # fillers and stumbles taken out; ``text`` is always the line as heard


class TranslationOut(BaseModel):
    id: uuid.UUID
    source_language: str
    target_language: str
    translated_text: str
    corrected_text: str | None
    back_translation: str | None
    confidence: float | None
    confidence_band: str
    warnings: list[Warning]
    protected_terms: list[ProtectedTerm]
    provider: str | None
    is_mock: bool


class TurnOut(BaseModel):
    transcript: TranscriptOut
    translation: TranslationOut | None
    audio_url: str | None = None
    tts_error: str | None = None
    text_only: bool = False  # the listener's language has no spoken playback; show the text
    latency_ms: dict[str, int] = {}


class CorrectionRequest(Strict):
    corrected_text: str | None = Field(default=None, max_length=4000)

    @model_validator(mode="after")
    def _not_blank(self) -> CorrectionRequest:
        if self.corrected_text is not None and not self.corrected_text.strip():
            self.corrected_text = None  # blank clears the correction, the original stays
        return self


class WsTicket(BaseModel):
    ticket: str
    expires_in: int
    url: str


class LanguageCoverage(BaseModel):
    code: str
    name: str
    native_name: str
    asr: str
    mt: str
    tts: str | None  # None: text only, no spoken playback in this language
    voice: bool
    rtl: bool
    is_mock: bool
