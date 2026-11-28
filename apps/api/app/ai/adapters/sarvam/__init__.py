"""Sarvam AI adapters: speech-to-text (Saaras), text language ID, translation (Mayura / Sarvam-Translate)
and text-to-speech (Bulbul). Each capability is registered independently, so Sarvam can serve any
subset of capabilities while others use different vendors.

Documented limits handled here: speech-to-text REST takes ~30 s of audio per request (longer turns are
split), mayura:v1 takes 1000 characters per request, text-to-speech takes 2500 characters.
"""

from __future__ import annotations

import base64
import io
import json
import re
import wave
from collections.abc import AsyncIterator

from app.ai.adapters.sarvam import client
from app.ai.adapters.sarvam.client import (
    FULL_LANGUAGES,
    PROVIDER,
    SUPPORTED_LANGUAGES,
    from_sarvam,
    get_sarvam_settings,
    to_sarvam,
)
from app.ai.interfaces import (
    AIProvider,
    ASRHints,
    ASRPartial,
    ASRResult,
    AudioInput,
    Glossary,
    LanguageCode,
    LanguageIdResult,
    ProviderCapabilities,
    ProviderError,
    ProviderMeta,
    TranslationResult,
    TTSResult,
    Usage,
    VoiceSpec,
)
from app.ai.interfaces.common import Capability
from app.ai.interfaces.speech import AudioEncoding
from app.ai.registry import register_adapter

MAX_STT_CHUNK_MS = 25_000  # stay well inside the ~30 s REST limit
MAX_MT_CHARS = 1000
MAX_TTS_CHARS = 2500
MAX_KEYTERMS = 50


def _meta(model: str | None, request_id: str | None = None) -> ProviderMeta:
    return ProviderMeta(provider=PROVIDER, model=model, is_mock=False, request_id=request_id)


def pcm16_to_wav(pcm: bytes, sample_rate: int, channels: int = 1) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(pcm)
    return buf.getvalue()


def split_pcm16(pcm: bytes, sample_rate: int, max_ms: int = MAX_STT_CHUNK_MS) -> list[bytes]:
    bytes_per_chunk = int(sample_rate * max_ms / 1000) * 2
    return [pcm[i : i + bytes_per_chunk] for i in range(0, len(pcm), bytes_per_chunk)] or [b""]


def split_text(text: str, max_chars: int) -> list[str]:
    """Split on sentence boundaries (incl. Devanagari danda) without cutting words."""
    if len(text) <= max_chars:
        return [text]
    sentences = re.split(r"(?<=[.!?।॥])\s+", text)
    chunks, current = [], ""
    for sentence in sentences:
        while len(sentence) > max_chars:  # pathological single sentence: hard wrap on spaces
            cut = sentence.rfind(" ", 0, max_chars)
            cut = cut if cut > 0 else max_chars
            chunks.append(sentence[:cut].strip())
            sentence = sentence[cut:].strip()
        if len(current) + len(sentence) + 1 > max_chars and current:
            chunks.append(current.strip())
            current = ""
        current = f"{current} {sentence}" if current else sentence
    if current.strip():
        chunks.append(current.strip())
    return chunks


_MIME = {"wav": "audio/wav", "webm_opus": "audio/webm", "ogg_opus": "audio/ogg", "mp3": "audio/mpeg"}


class _SarvamBase(AIProvider):
    name = PROVIDER
    is_mock = False

    @classmethod
    def config_problems(cls) -> list[str]:
        return client.config_problems()


@register_adapter(Capability.ASR, PROVIDER)
class SarvamASR(_SarvamBase):
    """Saaras speech-to-text. Auto-detects the language when none is given (one call, no separate LID)."""

    capabilities = ProviderCapabilities(
        languages=SUPPORTED_LANGUAGES,
        streaming=False,
        extras={"auto_language": True, "word_confidence": False, "diarization": False},
    )

    async def _transcribe_file(
        self, payload: bytes, filename: str, mime: str, language: LanguageCode | None, hints: ASRHints
    ) -> dict[str, object]:
        s = get_sarvam_settings()
        data: dict[str, str] = {
            "model": s.stt_model,
            "mode": "transcribe",
            "language_code": to_sarvam(language) if language else "unknown",
        }
        if hints.phrases and s.stt_model.startswith("saaras:v4"):
            data["keyterms"] = json.dumps([p[:64] for p in hints.phrases[:MAX_KEYTERMS]], ensure_ascii=False)
        return await client.post("/speech-to-text", data=data, files={"file": (filename, payload, mime)})

    async def transcribe(
        self, audio: AudioInput, language: LanguageCode | None, hints: ASRHints
    ) -> ASRResult:
        s = get_sarvam_settings()
        if audio.encoding == "pcm16":
            parts = [
                ("turn.wav", pcm16_to_wav(chunk, audio.sample_rate_hz, audio.channels), "audio/wav")
                for chunk in split_pcm16(audio.data, audio.sample_rate_hz)
            ]
        else:
            ext = {"webm_opus": "webm", "ogg_opus": "ogg"}.get(audio.encoding, audio.encoding)
            parts = [(f"turn.{ext}", audio.data, _MIME.get(audio.encoding, "application/octet-stream"))]

        texts: list[str] = []
        detected: str | None = None
        probability: float | None = None
        request_id: str | None = None
        for filename, payload, mime in parts:
            body = await self._transcribe_file(payload, filename, mime, language or (detected or None), hints)
            texts.append(str(body.get("transcript") or "").strip())
            if detected is None:
                detected = from_sarvam(body.get("language_code"))  # type: ignore[arg-type]
                prob = body.get("language_probability")
                probability = float(prob) if isinstance(prob, int | float) else None
                request_id = body.get("request_id")  # type: ignore[assignment]
        return ASRResult(
            meta=_meta(s.stt_model, request_id),
            text=" ".join(t for t in texts if t),
            language=language or detected,
            confidence=None,  # Saaras returns no transcription confidence
            usage=Usage(input_units=audio.duration_ms, unit_type="audio_ms"),
            language_confidence=probability,
        )

    async def stream(
        self, frames: AsyncIterator[bytes], language: LanguageCode | None, hints: ASRHints
    ) -> AsyncIterator[ASRPartial]:
        # REST adapter: collect the turn, then return one final result (streaming WS is a later option).
        pcm = b"".join([f async for f in frames])
        result = await self.transcribe(AudioInput(data=pcm), language, hints)
        yield ASRPartial(text=result.text, is_final=True)


@register_adapter(Capability.LANGID, PROVIDER)
class SarvamLanguageId(_SarvamBase):
    capabilities = ProviderCapabilities(languages=FULL_LANGUAGES, extras={"confidence": False})

    async def detect_text(self, text: str, candidates: list[LanguageCode]) -> LanguageIdResult:
        body = await client.post("/text-lid", json={"input": text[:1000]})
        lang = from_sarvam(body.get("language_code"))
        if lang is None:
            raise ProviderError("invalid_input", "Sarvam could not identify the language", provider=PROVIDER)
        return LanguageIdResult(
            meta=_meta("text-lid", body.get("request_id")),
            language=lang,
            confidence=None,
            usage=Usage(input_units=len(text), unit_type="chars"),
        )

    async def detect_audio(self, audio: AudioInput, candidates: list[LanguageCode]) -> LanguageIdResult:
        asr = await SarvamASR().transcribe(audio, None, ASRHints())
        if not asr.language:
            raise ProviderError(
                "invalid_input", "Sarvam could not identify the spoken language", provider=PROVIDER
            )
        return LanguageIdResult(
            meta=asr.meta, language=asr.language, confidence=asr.language_confidence, usage=asr.usage
        )


@register_adapter(Capability.MT, PROVIDER)
class SarvamTranslation(_SarvamBase):
    capabilities = ProviderCapabilities(
        languages=SUPPORTED_LANGUAGES, extras={"glossary": False, "confidence": False}
    )

    async def translate(
        self, text: str, source: LanguageCode, target: LanguageCode, glossary: Glossary | None
    ) -> TranslationResult:
        s = get_sarvam_settings()
        if source == target:
            return TranslationResult(
                meta=_meta(None), text=text, source=source, target=target, confidence=1.0
            )
        # mayura:v1 covers 11 languages; any other pair goes to the wider sarvam-translate model.
        model = s.mt_model
        if model.startswith("mayura") and not (source in FULL_LANGUAGES and target in FULL_LANGUAGES):
            model = s.mt_wide_model
        limit = MAX_MT_CHARS if model.startswith("mayura") else 2000
        out: list[str] = []
        request_id: str | None = None
        for chunk in split_text(text, limit):
            payload: dict[str, object] = {
                "input": chunk,
                "source_language_code": to_sarvam(source),
                "target_language_code": to_sarvam(target),
                "model": model,
                "mode": s.mt_mode if model.startswith("mayura") else "formal",
                # Keep 0-9 digits so dose/number fidelity checks compare like with like.
                "numerals_format": "international",
            }
            body = await client.post("/translate", json=payload)
            out.append(str(body.get("translated_text") or "").strip())
            request_id = request_id or body.get("request_id")
        translated = " ".join(o for o in out if o)
        return TranslationResult(
            meta=_meta(model, request_id),
            text=translated,
            source=source,
            target=target,
            confidence=None,
            usage=Usage(input_units=len(text), output_units=len(translated), unit_type="chars"),
        )


@register_adapter(Capability.TTS, PROVIDER)
class SarvamTTS(_SarvamBase):
    capabilities = ProviderCapabilities(languages=FULL_LANGUAGES, extras={"ssml": False})

    async def synthesize(
        self, text: str, language: LanguageCode, voice: VoiceSpec, encoding: AudioEncoding
    ) -> TTSResult:
        s = get_sarvam_settings()
        speaker = voice.voice_id or s.tts_voices.get(language)
        if not speaker:
            raise ProviderError(
                "unsupported", f"No Sarvam voice configured for '{language}'", provider=PROVIDER
            )
        codec = "wav" if encoding == "wav" else s.tts_codec
        audio = b""
        request_id: str | None = None
        for chunk in split_text(text, MAX_TTS_CHARS):
            body = await client.post(
                "/text-to-speech",
                json={
                    "text": chunk,
                    "language_code": to_sarvam(language),
                    "model": s.tts_model,
                    "speaker": speaker,
                    "pace": voice.speaking_rate * s.tts_pace,
                    "speech_sample_rate": s.tts_sample_rate,
                    "output_audio_codec": codec,
                    "enable_preprocessing": s.tts_preprocessing,
                },
            )
            audios = body.get("audios") or []
            if not audios:
                raise ProviderError("transient", "Sarvam returned no audio", provider=PROVIDER)
            audio += base64.b64decode(audios[0])
            request_id = request_id or body.get("request_id")
        duration = _wav_duration_ms(audio) if codec == "wav" else max(400, len(text) * 70)  # mp3: estimate
        return TTSResult(
            meta=_meta(s.tts_model, request_id),
            audio=audio,
            encoding="wav" if codec == "wav" else "mp3",
            sample_rate_hz=s.tts_sample_rate,
            duration_ms=duration,
            usage=Usage(input_units=len(text), unit_type="chars"),
        )


def _wav_duration_ms(data: bytes) -> int:
    try:
        with wave.open(io.BytesIO(data)) as w:
            return int(w.getnframes() / w.getframerate() * 1000)
    except (wave.Error, EOFError):
        return 0
