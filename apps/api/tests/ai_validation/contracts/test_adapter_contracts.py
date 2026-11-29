"""Shared contract suite: every adapter of a capability must satisfy these.

Real vendor adapters are added to the parametrize lists as they are implemented (Phase 2+),
running against recorded fixtures by default and live with RUN_LIVE_AI_TESTS=1.
"""

from __future__ import annotations

import io
import wave
from collections.abc import Iterator
from typing import Any

import pytest
from pydantic import BaseModel

from app.ai.interfaces import (
    ASRHints,
    ASRProvider,
    AudioInput,
    Capability,
    LanguageIdProvider,
    LLMInputs,
    LLMProvider,
    ProviderError,
    SourceDocument,
    TranslationProvider,
    TTSProvider,
    VoiceSpec,
)
from app.ai.registry import available_adapters, get_provider
from tests.ai_validation.anthropic_fake import fake_anthropic
from tests.ai_validation.openai_fake import fake_openai
from tests.ai_validation.sarvam_fake import fake_sarvam


@pytest.fixture(autouse=True)
def _vendor_fakes() -> Iterator[None]:
    """Real vendor adapters run against documented-shape fakes (live calls need RUN_LIVE_AI_TESTS=1)."""
    with fake_sarvam(), fake_anthropic(), fake_openai():
        yield


def _providers(cap: Capability) -> list[Any]:
    return [get_provider(cap, name) for name in available_adapters(cap) if not name.startswith("test_")]


SILENCE = AudioInput(data=b"\x00\x00" * 16000, encoding="pcm16", sample_rate_hz=16000)  # 1 s


@pytest.mark.parametrize("provider", _providers(Capability.ASR), ids=lambda p: p.name)
async def test_asr_contract(provider: Any) -> None:
    assert isinstance(provider, ASRProvider)
    result = await provider.transcribe(SILENCE, "kn", ASRHints(mock_transcript="ನನಗೆ ಜ್ವರ ಇದೆ"))
    assert isinstance(result.text, str) and result.text
    assert result.meta.provider == provider.name
    assert result.meta.is_mock == provider.is_mock
    assert result.usage.unit_type == "audio_ms"


@pytest.mark.parametrize("provider", _providers(Capability.LANGID), ids=lambda p: p.name)
async def test_langid_contract(provider: Any) -> None:
    assert isinstance(provider, LanguageIdProvider)
    result = await provider.detect_text("ನನಗೆ ಜ್ವರ ಇದೆ", ["kn", "en"])
    assert result.language in ("kn", "en")
    assert result.confidence is None or 0.0 <= result.confidence <= 1.0  # vendors may not score
    hindi = await provider.detect_text("मुझे बुखार है", ["hi", "en"])
    assert hindi.language == "hi"


@pytest.mark.parametrize("provider", _providers(Capability.MT), ids=lambda p: p.name)
async def test_translation_contract(provider: Any) -> None:
    assert isinstance(provider, TranslationProvider)
    result = await provider.translate("How many days?", "en", "kn", None)
    assert result.text and result.source == "en" and result.target == "kn"
    same = await provider.translate("Paracetamol 650 mg", "en", "en", None)
    assert same.text == "Paracetamol 650 mg"


@pytest.mark.parametrize("provider", _providers(Capability.TTS), ids=lambda p: p.name)
async def test_tts_contract(provider: Any) -> None:
    assert isinstance(provider, TTSProvider)
    result = await provider.synthesize("ಎಷ್ಟು ದಿನಗಳಿಂದ?", "kn", VoiceSpec(), "wav")
    assert result.duration_ms > 0 and len(result.audio) > 44
    if result.encoding == "wav":
        with wave.open(io.BytesIO(result.audio)) as w:
            assert w.getframerate() == result.sample_rate_hz


class _Draft(BaseModel):
    chief_complaint: str
    status: str = "draft"


@pytest.mark.parametrize("provider", _providers(Capability.LLM), ids=lambda p: p.name)
async def test_llm_contract(provider: Any) -> None:
    assert isinstance(provider, LLMProvider)
    out = await provider.generate_structured(
        "test",
        _Draft,
        LLMInputs(
            instructions="Extract", data={"segments": []}, mock_output={"chief_complaint": "Fever for 3 days"}
        ),
    )
    assert isinstance(out.output, _Draft) and out.output.chief_complaint == "Fever for 3 days"
    if not provider.capabilities.extras.get("citations", True):
        return  # adapter declares no citation support yet
    answer = await provider.answer_with_citations("history_qa", "Allergies?", [])
    assert answer.not_found is True  # never invents an answer without sources
    cited = await provider.answer_with_citations(
        "history_qa",
        "Allergies?",
        [SourceDocument(id="rec1", title="Allergy record", text="Penicillin: rash")],
    )
    assert cited.citations and cited.citations[0].document_id == "rec1"


async def test_mock_llm_refuses_to_invent_required_clinical_fields() -> None:
    provider = get_provider(Capability.LLM, "mock")
    with pytest.raises(ProviderError) as exc:
        await provider.generate_structured("test", _Draft, LLMInputs(instructions="Extract"))
    assert exc.value.kind == "unsupported"


def test_every_capability_has_an_adapter() -> None:
    for cap in Capability:
        assert available_adapters(cap), cap
