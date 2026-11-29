"""Sarvam adapter: request shapes match the documented API; responses and errors map correctly."""

from __future__ import annotations

import json

import pytest

from app.ai.adapters.sarvam import (
    SarvamASR,
    SarvamLanguageId,
    SarvamTranslation,
    SarvamTTS,
    split_pcm16,
    split_text,
)
from app.ai.interfaces import ASRHints, AudioInput, ProviderError, VoiceSpec
from tests.ai_validation.sarvam_fake import fake_sarvam

ONE_SECOND = AudioInput(data=b"\x00\x00" * 16000)


async def test_asr_auto_detect_request_and_response() -> None:
    with fake_sarvam() as fake:
        result = await SarvamASR().transcribe(ONE_SECOND, None, ASRHints(phrases=["Paracetamol", "Dolo 650"]))
    req = fake.requests[0]
    assert req.headers["api-subscription-key"] == "test-key-not-real"
    body = req.content.decode("latin-1")
    assert 'name="model"\r\n\r\nsaaras:v4' in body
    assert 'name="language_code"\r\n\r\nunknown' in body
    assert 'filename="turn.wav"' in body and "RIFF" in body
    assert 'name="keyterms"' in body and "Paracetamol" in body
    assert result.language == "kn"
    assert result.language_confidence == pytest.approx(0.93)
    assert result.confidence is None  # Saaras gives no transcription confidence; never invent one
    assert result.meta.provider == "sarvam" and result.meta.is_mock is False
    assert result.usage.input_units == 1000


async def test_asr_known_language_and_long_audio_is_chunked() -> None:
    long_audio = AudioInput(data=b"\x00\x00" * 16000 * 60)  # 60 s -> 3 chunks of <=25 s
    with fake_sarvam(transcript="part") as fake:
        result = await SarvamASR().transcribe(long_audio, "hi", ASRHints())
    assert len(fake.requests) == 3
    assert all('name="language_code"\r\n\r\nhi-IN' in r.content.decode("latin-1") for r in fake.requests)
    assert result.text == "part part part"
    assert result.language == "hi"


async def test_translation_payload_keeps_international_numerals() -> None:
    with fake_sarvam(translations={"Take one tablet twice daily": "ದಿನಕ್ಕೆ ಎರಡು ಬಾರಿ ಒಂದು ಮಾತ್ರೆ"}) as fake:
        result = await SarvamTranslation().translate("Take one tablet twice daily", "en", "kn", None)
    payload = json.loads(fake.requests[0].content)
    assert payload == {
        "input": "Take one tablet twice daily",
        "source_language_code": "en-IN",
        "target_language_code": "kn-IN",
        "model": "mayura:v1",
        "mode": "formal",
        "numerals_format": "international",
    }
    assert result.text == "ದಿನಕ್ಕೆ ಎರಡು ಬಾರಿ ಒಂದು ಮಾತ್ರೆ"
    assert result.confidence is None


async def test_translation_same_language_is_passthrough() -> None:
    with fake_sarvam() as fake:
        result = await SarvamTranslation().translate("Paracetamol 650 mg", "en", "en", None)
    assert fake.requests == [] and result.text == "Paracetamol 650 mg"


async def test_text_language_id() -> None:
    with fake_sarvam():
        result = await SarvamLanguageId().detect_text("ನನಗೆ ಜ್ವರ ಇದೆ", ["kn", "en"])
    assert result.language == "kn" and result.confidence is None


async def test_tts_uses_configured_voice_and_decodes_audio() -> None:
    with fake_sarvam() as fake:
        result = await SarvamTTS().synthesize("ಎಷ್ಟು ದಿನಗಳಿಂದ?", "kn", VoiceSpec(), "mp3")
    payload = json.loads(fake.requests[0].content)
    assert payload["model"] == "bulbul:v4-flash"
    assert payload["speaker"] == "chaitra_kn_conversation"
    assert payload["language_code"] == "kn-IN"
    assert payload["output_audio_codec"] == "mp3"
    assert result.audio.startswith(b"ID3") and result.encoding == "mp3"


@pytest.mark.parametrize(
    ("status", "code", "kind"),
    [
        (403, "invalid_api_key_error", "auth"),
        (429, "insufficient_quota_error", "auth"),
        (429, "rate_limit_exceeded_error", "rate_limited"),
        (400, "invalid_request_error", "invalid_input"),
        (503, "model_call_error", "transient"),
    ],
)
async def test_error_mapping(status: int, code: str, kind: str) -> None:
    body = {"error": {"code": code, "message": "vendor text must not leak", "request_id": "req_x"}}
    with fake_sarvam(fail_with=(status, body)), pytest.raises(ProviderError) as exc:
        await SarvamTranslation().translate("hello", "en", "kn", None)
    assert exc.value.kind == kind
    assert "vendor text must not leak" not in str(exc.value)
    assert "req_x" in str(exc.value)


async def test_missing_api_key_is_an_auth_error_and_a_startup_problem() -> None:
    assert SarvamASR.config_problems() == ["SARVAM_API_KEY is not set"]
    with pytest.raises(ProviderError) as exc:
        await SarvamASR().transcribe(ONE_SECOND, "kn", ASRHints())
    assert exc.value.kind == "auth"


def test_text_and_audio_splitting() -> None:
    assert split_text("short", 100) == ["short"]
    long = "First sentence. " * 100
    chunks = split_text(long, 1000)
    assert all(len(c) <= 1000 for c in chunks) and "".join(chunks).replace(" ", "") == long.replace(" ", "")
    assert len(split_pcm16(b"\x00" * 16000 * 2 * 26, 16000)) == 2


async def test_text_only_language_pairs_use_the_wide_translation_model() -> None:
    with fake_sarvam(translations={"I have fever": "مجھے بخار ہے"}) as fake:
        result = await SarvamTranslation().translate("I have fever", "en", "ur", None)
    payload = json.loads(fake.requests[0].content)
    assert payload["model"] == "sarvam-translate:v1"
    assert payload["target_language_code"] == "ur-IN"
    assert payload["mode"] == "formal"  # the only mode sarvam-translate supports
    assert result.meta.model == "sarvam-translate:v1"
    assert result.text == "مجھے بخار ہے"


def test_capability_language_lists_match_sarvam_coverage() -> None:
    assert "ur" in SarvamASR.capabilities.languages and "sat" in SarvamTranslation.capabilities.languages
    assert "ur" not in SarvamTTS.capabilities.languages
    assert "ur" not in SarvamLanguageId.capabilities.languages


def _mode(request: object) -> str:
    body = request.content.decode("latin-1")  # type: ignore[attr-defined]
    return body.split('name="mode"\r\n\r\n', 1)[1].split("\r\n", 1)[0]


async def test_recognition_mode_follows_the_language() -> None:
    """English keeps numbers as digits (transcribe); Indian languages keep English words and medicine names
    in English letters (codemix), which the medicine and dose checks read."""
    with fake_sarvam() as fake:
        await SarvamASR().transcribe(ONE_SECOND, "en", ASRHints())
        await SarvamASR().transcribe(ONE_SECOND, "kn", ASRHints())
    assert [_mode(r) for r in fake.requests] == ["transcribe", "codemix"]


async def test_unknown_language_detected_as_english_is_recognised_again_in_english_mode() -> None:
    with fake_sarvam(detected_language="en-IN", transcript="Take Dolo 650") as fake:
        result = await SarvamASR().transcribe(ONE_SECOND, None, ASRHints())
    assert [_mode(r) for r in fake.requests] == ["codemix", "transcribe"]
    assert 'name="language_code"\r\n\r\nen-IN' in fake.requests[1].content.decode("latin-1")
    assert result.text == "Take Dolo 650" and result.language == "en"
    assert result.language_confidence == pytest.approx(0.93)  # from the detecting call


async def test_unknown_language_detected_as_kannada_needs_one_call() -> None:
    with fake_sarvam() as fake:
        result = await SarvamASR().transcribe(ONE_SECOND, None, ASRHints())
    assert [_mode(r) for r in fake.requests] == ["codemix"] and result.language == "kn"
