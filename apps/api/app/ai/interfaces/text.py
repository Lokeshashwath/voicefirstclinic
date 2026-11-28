"""Translation, LLM and clinical-extraction interfaces."""

from __future__ import annotations

from typing import Any, Generic, Protocol, TypeVar, runtime_checkable

from pydantic import BaseModel, Field

from app.ai.interfaces.common import LanguageCode, ProviderCapabilities, ProviderResult

T = TypeVar("T", bound=BaseModel)


class GlossaryEntry(BaseModel):
    term: str
    translation: str


class Glossary(BaseModel):
    entries: list[GlossaryEntry] = Field(default_factory=list)


class TranslationResult(ProviderResult):
    text: str
    source: LanguageCode
    target: LanguageCode
    confidence: float | None = None


@runtime_checkable
class TranslationProvider(Protocol):
    name: str
    is_mock: bool
    capabilities: ProviderCapabilities

    async def translate(
        self, text: str, source: LanguageCode, target: LanguageCode, glossary: Glossary | None
    ) -> TranslationResult: ...


class LLMInputs(BaseModel):
    """Untrusted data (transcripts, records) goes in ``data``, never into ``instructions``."""

    instructions: str
    data: dict[str, Any] = Field(default_factory=dict)
    max_output_tokens: int = 16000
    effort: str | None = None
    mock_output: dict[str, Any] | None = None  # development/test only; ignored by real adapters


class StructuredResult(ProviderResult, Generic[T]):
    output: T


class SourceDocument(BaseModel):
    id: str
    title: str
    text: str


class Citation(BaseModel):
    document_id: str
    quote: str


class AnswerSegment(BaseModel):
    """One piece of the answer and the quotes it rests on (empty for connecting text)."""

    text: str
    citations: list[Citation] = Field(default_factory=list)


class CitedAnswer(ProviderResult):
    answer: str
    citations: list[Citation] = Field(default_factory=list)
    segments: list[AnswerSegment] = Field(default_factory=list)  # the answer, piece by piece, with citations
    not_found: bool = False


@runtime_checkable
class LLMProvider(Protocol):
    name: str
    is_mock: bool
    capabilities: ProviderCapabilities

    async def generate_structured(
        self, task: str, schema: type[T], inputs: LLMInputs
    ) -> StructuredResult[T]: ...

    async def answer_with_citations(
        self, task: str, question: str, documents: list[SourceDocument]
    ) -> CitedAnswer: ...


class TranscriptSegmentInput(BaseModel):
    id: str
    speaker_role: str
    language: LanguageCode
    text: str


class PatientContext(BaseModel):
    """Pseudonymous clinical context only: no name, phone or address."""

    age_years: int | None = None
    gender: str | None = None
    allergies: list[str] = Field(default_factory=list)
    active_medications: list[str] = Field(default_factory=list)


@runtime_checkable
class ClinicalExtractionProvider(Protocol):
    """Phase 3/4 refine the concrete schemas (ScribeDraft, PrescriptionDraft, DischargeDraft)."""

    name: str
    is_mock: bool
    capabilities: ProviderCapabilities

    async def extract(
        self,
        task: str,
        schema: type[T],
        segments: list[TranscriptSegmentInput],
        context: PatientContext,
        mock_output: dict[str, Any] | None = None,
    ) -> StructuredResult[T]: ...
