"""Shared types for every AI capability interface (see AI_PROVIDERS.md § 2)."""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

LanguageCode = str  # BCP-47 primary subtag, e.g. "en", "kn", "hi"


class Capability(StrEnum):
    ASR = "asr"
    LANGID = "langid"
    MT = "mt"
    TTS = "tts"
    LLM = "llm"
    EXTRACTION = "extraction"


class ProviderMeta(BaseModel):
    """Attached to every AI result and surfaced to clients. Never contains PHI."""

    model_config = ConfigDict(frozen=True)

    provider: str
    model: str | None = None
    is_mock: bool = False
    latency_ms: int = 0
    request_id: str | None = None
    fallback_from: str | None = None


class Usage(BaseModel):
    input_units: int = 0
    output_units: int = 0
    unit_type: Literal["audio_ms", "chars", "tokens", "requests"] = "requests"


class ProviderResult(BaseModel):
    meta: ProviderMeta
    usage: Usage = Field(default_factory=Usage)


ErrorKind = Literal["transient", "rate_limited", "invalid_input", "auth", "unsupported", "refused"]

RETRYABLE_KINDS: frozenset[str] = frozenset({"transient", "rate_limited"})


class ProviderError(Exception):
    """Adapters translate every vendor error into this. Vendor payloads never propagate upward."""

    def __init__(self, kind: ErrorKind, message: str, *, provider: str, retry_after_s: float | None = None):
        super().__init__(message)
        self.kind = kind
        self.provider = provider
        self.retry_after_s = retry_after_s

    @property
    def retryable(self) -> bool:
        return self.kind in RETRYABLE_KINDS


class ProviderCapabilities(BaseModel):
    languages: list[LanguageCode] = Field(default_factory=list)  # empty = any
    streaming: bool = False
    extras: dict[str, bool] = Field(default_factory=dict)


class AIProvider:
    """Base for adapters: a name, mock flag and declared capabilities."""

    name: str = "base"
    is_mock: bool = False
    capabilities: ProviderCapabilities = ProviderCapabilities()

    @classmethod
    def config_problems(cls) -> list[str]:
        """Missing credentials/settings, checked at startup when this adapter is routed to."""
        return []

    def supports_language(self, language: LanguageCode | None) -> bool:
        return not self.capabilities.languages or language is None or language in self.capabilities.languages
