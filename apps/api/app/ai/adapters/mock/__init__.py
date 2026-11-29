"""DEVELOPMENT-ONLY mock adapters for every AI capability.

These are NOT real AI. Every result carries ``meta.is_mock = True``; the UI shows a
"DEVELOPMENT ONLY — NOT REAL AI" banner, and production startup refuses them.
Outputs are deterministic so tests are stable.
"""

from __future__ import annotations

import io
import math
import re
import struct
import wave
from collections.abc import AsyncIterator
from typing import Any, TypeVar, cast

from pydantic import BaseModel, ValidationError

from app.ai.interfaces import (
    AIProvider,
    ASRHints,
    ASRPartial,
    ASRResult,
    AudioInput,
    CitedAnswer,
    Glossary,
    LanguageCode,
    LanguageIdResult,
    LLMInputs,
    PatientContext,
    ProviderCapabilities,
    ProviderError,
    ProviderMeta,
    SourceDocument,
    StructuredResult,
    TranscriptSegmentInput,
    TranslationResult,
    TTSResult,
    Usage,
    VoiceSpec,
)
from app.ai.interfaces.common import Capability
from app.ai.interfaces.speech import AudioEncoding, LanguageScore, WordConfidence
from app.ai.interfaces.text import AnswerSegment, Citation
from app.ai.registry import register_adapter

T = TypeVar("T", bound=BaseModel)

MOCK_MODEL = "mock-1"


def _meta() -> ProviderMeta:
    return ProviderMeta(provider="mock", model=MOCK_MODEL, is_mock=True)


class _MockBase(AIProvider):
    name = "mock"
    is_mock = True
    capabilities = ProviderCapabilities(languages=[], streaming=True)


_KANNADA = re.compile(r"[ಀ-೿]")
_DEVANAGARI = re.compile(r"[ऀ-ॿ]")


def detect_script_language(text: str) -> LanguageCode:
    if _KANNADA.search(text):
        return "kn"
    if _DEVANAGARI.search(text):
        return "hi"
    return "en"


@register_adapter(Capability.ASR, "mock")
class MockASR(_MockBase):
    async def transcribe(
        self, audio: AudioInput, language: LanguageCode | None, hints: ASRHints
    ) -> ASRResult:
        text = hints.mock_transcript or f"[MOCK ASR {language or 'auto'}] {audio.duration_ms} ms of audio"
        detected = language or detect_script_language(text)
        words = [WordConfidence(word=w, confidence=0.99) for w in text.split()]
        return ASRResult(
            meta=_meta(),
            text=text,
            language=detected,
            confidence=0.99,
            words=words,
            usage=Usage(input_units=audio.duration_ms, unit_type="audio_ms"),
        )

    async def stream(
        self, frames: AsyncIterator[bytes], language: LanguageCode | None, hints: ASRHints
    ) -> AsyncIterator[ASRPartial]:
        """A partial every 500 ms of audio (16 kHz PCM16), then the final, like a real streaming provider."""
        step, total, mark = 16000, 0, 16000
        words = (hints.mock_transcript or "").split()
        async for frame in frames:
            total += len(frame)
            if total >= mark:
                mark += step
                shown = " ".join(words[: total // step]) if words else None
                yield ASRPartial(text=shown or f"[MOCK ASR {language or 'auto'}] {total // 32} ms of audio")
        text = hints.mock_transcript or f"[MOCK ASR {language or 'auto'}] {total // 32} ms of audio"
        yield ASRPartial(
            text=text,
            is_final=True,
            language=language or detect_script_language(text),
            usage=Usage(input_units=total // 32, unit_type="audio_ms"),
            meta=_meta(),
        )


@register_adapter(Capability.LANGID, "mock")
class MockLanguageId(_MockBase):
    async def detect_text(self, text: str, candidates: list[LanguageCode]) -> LanguageIdResult:
        guess = detect_script_language(text)
        if candidates and guess not in candidates:
            guess = candidates[0]
        alts = [LanguageScore(language=c, confidence=0.05) for c in candidates if c != guess]
        return LanguageIdResult(
            meta=_meta(),
            language=guess,
            confidence=0.9,
            alternatives=alts,
            usage=Usage(input_units=len(text), unit_type="chars"),
        )

    async def detect_audio(self, audio: AudioInput, candidates: list[LanguageCode]) -> LanguageIdResult:
        guess = candidates[0] if candidates else "en"
        return LanguageIdResult(
            meta=_meta(),
            language=guess,
            confidence=0.5,
            usage=Usage(input_units=audio.duration_ms, unit_type="audio_ms"),
        )


# Tiny synthetic phrase table so demos show something sensible. Not a translation engine.
_PHRASES: dict[tuple[str, str], dict[str, str]] = {
    ("kn", "en"): {"ನನಗೆ ಜ್ವರ ಇದೆ": "I have a fever", "ತಲೆ ನೋವು": "Headache"},
    ("en", "kn"): {"How many days?": "ಎಷ್ಟು ದಿನಗಳಿಂದ?", "Any cough?": "ಕೆಮ್ಮು ಇದೆಯಾ?"},
    ("hi", "en"): {"मुझे बुखार है": "I have a fever"},
    ("en", "hi"): {"How many days?": "कितने दिनों से?"},
}


@register_adapter(Capability.MT, "mock")
class MockTranslation(_MockBase):
    async def translate(
        self, text: str, source: LanguageCode, target: LanguageCode, glossary: Glossary | None
    ) -> TranslationResult:
        if source == target:
            return TranslationResult(meta=_meta(), text=text, source=source, target=target, confidence=1.0)
        known = _PHRASES.get((source, target), {}).get(text.strip())
        out = known if known is not None else f"[MOCK {source}→{target}] {text}"
        return TranslationResult(
            meta=_meta(),
            text=out,
            source=source,
            target=target,
            confidence=0.95 if known else 0.5,
            usage=Usage(input_units=len(text), output_units=len(out), unit_type="chars"),
        )


def _tone_wav(duration_ms: int, sample_rate: int = 16000, freq: float = 440.0) -> bytes:
    n = int(sample_rate * duration_ms / 1000)
    frames = b"".join(
        struct.pack("<h", int(3000 * math.sin(2 * math.pi * freq * i / sample_rate))) for i in range(n)
    )
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(frames)
    return buf.getvalue()


@register_adapter(Capability.TTS, "mock")
class MockTTS(_MockBase):
    async def synthesize(
        self, text: str, language: LanguageCode, voice: VoiceSpec, encoding: AudioEncoding
    ) -> TTSResult:
        duration = max(300, min(3000, len(text) * 40))
        return TTSResult(
            meta=_meta(),
            audio=_tone_wav(duration),
            encoding="wav",
            sample_rate_hz=16000,
            duration_ms=duration,
            usage=Usage(input_units=len(text), unit_type="chars"),
        )


def _mock_structured(schema: type[T], mock_output: dict[str, Any] | None, provider: str) -> T:
    try:
        return schema.model_validate(mock_output) if mock_output is not None else schema()
    except ValidationError as exc:
        raise ProviderError(
            "unsupported",
            "Mock LLM cannot invent clinical output: supply a schema-valid mock_output fixture",
            provider=provider,
        ) from exc


@register_adapter(Capability.LLM, "mock")
class MockLLM(_MockBase):
    async def generate_structured(self, task: str, schema: type[T], inputs: LLMInputs) -> StructuredResult[T]:
        output = _mock_structured(schema, inputs.mock_output, self.name)
        result_type: Any = StructuredResult[schema]  # type: ignore[valid-type]
        return cast(
            StructuredResult[T],
            result_type(
                meta=_meta(),
                output=output,
                usage=Usage(input_units=len(inputs.instructions), unit_type="tokens"),
            ),
        )

    async def answer_with_citations(
        self, task: str, question: str, documents: list[SourceDocument]
    ) -> CitedAnswer:
        if not documents:
            return CitedAnswer(meta=_meta(), answer="Not found in this patient's records.", not_found=True)
        # Quote the first line of the (already ranked) top documents verbatim, so citations verify.
        segments = []
        for doc in documents[:3]:
            quote = (doc.text.splitlines() or [""])[0][:200]
            cite = Citation(document_id=doc.id, quote=quote)
            segments.append(AnswerSegment(text=f"[MOCK] {quote}", citations=[cite]))
        return CitedAnswer(
            meta=_meta(),
            answer=" ".join(seg.text for seg in segments),
            citations=[c for seg in segments for c in seg.citations],
            segments=segments,
        )


@register_adapter(Capability.EXTRACTION, "mock")
class MockExtraction(_MockBase):
    async def extract(
        self,
        task: str,
        schema: type[T],
        segments: list[TranscriptSegmentInput],
        context: PatientContext,
        mock_output: dict[str, Any] | None = None,
    ) -> StructuredResult[T]:
        output = _mock_structured(schema, mock_output, self.name)
        result_type: Any = StructuredResult[schema]  # type: ignore[valid-type]
        return cast(StructuredResult[T], result_type(meta=_meta(), output=output))
