"""ASR, language identification and TTS interfaces."""

from __future__ import annotations

import io
import wave
from collections.abc import AsyncIterator
from typing import Literal, Protocol, runtime_checkable

from pydantic import BaseModel, Field

from app.ai.interfaces.common import LanguageCode, ProviderCapabilities, ProviderMeta, ProviderResult, Usage

AudioEncoding = Literal["pcm16", "wav", "webm_opus", "ogg_opus", "mp3"]


class AudioInput(BaseModel):
    data: bytes
    encoding: AudioEncoding = "pcm16"
    sample_rate_hz: int = 16000
    channels: int = 1

    @property
    def duration_ms(self) -> int:
        """Exact for PCM16 and WAV; 0 (unknown) for compressed formats."""
        if self.encoding == "pcm16":
            return int(len(self.data) / (2 * self.channels) / self.sample_rate_hz * 1000)
        if self.encoding == "wav":
            try:
                with wave.open(io.BytesIO(self.data)) as w:
                    return int(w.getnframes() / w.getframerate() * 1000)
            except (wave.Error, EOFError):
                return 0
        return 0


class ASRHints(BaseModel):
    phrases: list[str] = Field(default_factory=list)  # medical vocabulary boosting where supported
    diarization: bool = False
    mock_transcript: str | None = None  # development/test only; ignored by real adapters


class WordConfidence(BaseModel):
    word: str
    confidence: float
    start_ms: int | None = None
    end_ms: int | None = None


class ASRResult(ProviderResult):
    text: str
    language: LanguageCode | None
    confidence: float | None = None
    language_confidence: float | None = None  # when the language was auto-detected
    words: list[WordConfidence] = Field(default_factory=list)


class ASRPartial(BaseModel):
    """One event of a streamed turn. ``stream()`` yields partials as speech arrives, then exactly one final
    event (``is_final``) carrying the whole turn's text, the detected language and the billed usage."""

    text: str
    is_final: bool = False
    language: LanguageCode | None = None  # when the language was auto-detected
    language_confidence: float | None = None  # final event only, where the vendor reports it
    usage: Usage | None = None  # final event only
    meta: ProviderMeta | None = None  # final event only


@runtime_checkable
class ASRProvider(Protocol):
    name: str
    is_mock: bool
    capabilities: ProviderCapabilities

    async def transcribe(
        self, audio: AudioInput, language: LanguageCode | None, hints: ASRHints
    ) -> ASRResult: ...

    def stream(
        self, frames: AsyncIterator[bytes], language: LanguageCode | None, hints: ASRHints
    ) -> AsyncIterator[ASRPartial]: ...


class LanguageScore(BaseModel):
    language: LanguageCode
    confidence: float


class LanguageIdResult(ProviderResult):
    language: LanguageCode
    confidence: float | None = None  # some vendors return no score
    alternatives: list[LanguageScore] = Field(default_factory=list)


@runtime_checkable
class LanguageIdProvider(Protocol):
    name: str
    is_mock: bool
    capabilities: ProviderCapabilities

    async def detect_audio(self, audio: AudioInput, candidates: list[LanguageCode]) -> LanguageIdResult: ...

    async def detect_text(self, text: str, candidates: list[LanguageCode]) -> LanguageIdResult: ...


class VoiceSpec(BaseModel):
    voice_id: str | None = None
    gender: Literal["female", "male", "neutral"] | None = None
    speaking_rate: float = 1.0


class TTSResult(ProviderResult):
    audio: bytes
    encoding: AudioEncoding
    sample_rate_hz: int
    duration_ms: int


@runtime_checkable
class TTSProvider(Protocol):
    name: str
    is_mock: bool
    capabilities: ProviderCapabilities

    async def synthesize(
        self, text: str, language: LanguageCode, voice: VoiceSpec, encoding: AudioEncoding
    ) -> TTSResult: ...
