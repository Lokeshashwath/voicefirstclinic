"""Sarvam AI adapters: speech-to-text (Saaras), text language ID, translation (Mayura / Sarvam-Translate)
and text-to-speech (Bulbul). Each capability is registered independently, so Sarvam can serve any
subset of capabilities while others use different vendors.

Documented limits handled here: speech-to-text REST takes ~30 s of audio per request (longer turns are
split), mayura:v1 takes 1000 characters per request, text-to-speech takes 2500 characters.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import io
import json
import re
import wave
from collections.abc import AsyncIterator
from urllib.parse import urlencode

import structlog
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake, InvalidStatus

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
REALTIME_PATH = "/speech-to-text-realtime/ws"
REALTIME_CHUNK_BYTES = 3200  # 100 ms of 16 kHz mono PCM16, the chunk size Sarvam recommends
REALTIME_SAMPLE_RATE = 16000

log = structlog.get_logger(__name__)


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
        streaming=True,  # realtime WebSocket (beta): see stream()
        extras={"auto_language": True, "word_confidence": False, "diarization": False},
    )

    async def _transcribe_file(
        self, payload: bytes, filename: str, mime: str, language: LanguageCode | None, hints: ASRHints
    ) -> dict[str, object]:
        s = get_sarvam_settings()
        data: dict[str, str] = {
            "model": s.stt_model,
            "mode": stt_mode_for(language),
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
            if detected is None:
                detected = from_sarvam(body.get("language_code"))  # type: ignore[arg-type]
                prob = body.get("language_probability")
                probability = float(prob) if isinstance(prob, int | float) else None
                request_id = body.get("request_id")  # type: ignore[assignment]
                if language is None and stt_mode_for(None) != stt_mode_for(detected):
                    # detected in codemix mode, but it is English: again in English's mode (digits, not words)
                    body = await self._transcribe_file(payload, filename, mime, detected, hints)
            texts.append(str(body.get("transcript") or "").strip())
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
        """One turn over Sarvam's realtime speech-to-text WebSocket (16 kHz mono PCM16 frames in).

        Yields the running text as Sarvam sends partial results, then one final event with the whole turn, the
        detected language and the billed audio. Sarvam may split a turn at a pause; the parts are joined.
        """
        s = get_sarvam_settings()
        if not s.api_key:
            raise ProviderError("auth", "SARVAM_API_KEY is not set", provider=PROVIDER)
        ws = await _realtime_connect(_realtime_url(language, hints), s.api_key)
        sent = 0

        async def pump() -> None:
            nonlocal sent
            pending = bytearray()
            async for frame in frames:
                pending.extend(frame)
                while len(pending) >= REALTIME_CHUNK_BYTES:
                    await ws.send(_audio_event(bytes(pending[:REALTIME_CHUNK_BYTES])))
                    sent += REALTIME_CHUNK_BYTES
                    del pending[:REALTIME_CHUNK_BYTES]
            if pending:
                await ws.send(_audio_event(bytes(pending)))
                sent += len(pending)
            await ws.send(json.dumps({"event": "end"}))  # Sarvam finalizes what it has, then closes

        sender = asyncio.create_task(pump())
        finals: list[str] = []
        detected: str | None = None
        confidence: float | None = None
        billed_s: float | None = None
        try:
            async with asyncio.timeout(s.stt_realtime_timeout_s):
                async for raw in ws:
                    msg = json.loads(raw)
                    event = msg.get("event")
                    if event == "transcript.partial":
                        text = " ".join([*finals, str(msg.get("text") or "").strip()]).strip()
                        if text:
                            yield ASRPartial(text=text, language=language or from_sarvam(msg.get("language")))
                    elif event == "transcript.final":
                        if part := str(msg.get("text") or "").strip():
                            finals.append(part)
                        if detected is None and msg.get("language"):
                            detected = from_sarvam(msg.get("language"))
                            raw_conf = msg.get("language_confidence")
                            confidence = float(raw_conf) if raw_conf is not None else None
                        if finals:
                            yield ASRPartial(text=" ".join(finals), language=language or detected)
                    elif event == "error":
                        if msg.get("is_fatal"):
                            raise _realtime_error(str(msg.get("code") or "unknown"), msg.get("status_code"))
                        log.warning("sarvam_realtime_warning", code=msg.get("code"))
                    elif event == "session.end":
                        billed = msg.get("audio_duration_s")
                        billed_s = float(billed) if isinstance(billed, int | float) else None
                        break
        except ConnectionClosed as exc:
            code = exc.rcvd.code if exc.rcvd is not None else None
            if code not in (1000, None) or not sender.done():
                raise _closed_error(code) from exc
        except TimeoutError as exc:
            raise ProviderError(
                "transient", "Sarvam realtime speech-to-text timed out", provider=PROVIDER
            ) from exc
        finally:
            if not sender.done():
                sender.cancel()
            with contextlib.suppress(asyncio.CancelledError, ConnectionClosed):
                await sender
            await ws.close()
        audio_ms = int(billed_s * 1000) if billed_s is not None else sent * 1000 // (2 * REALTIME_SAMPLE_RATE)
        yield ASRPartial(
            text=" ".join(finals),
            is_final=True,
            language=language or detected,
            language_confidence=confidence,
            usage=Usage(input_units=audio_ms, unit_type="audio_ms"),
            meta=_meta(s.stt_model),
        )


def _audio_event(pcm: bytes) -> str:
    return json.dumps({"event": "audio_input", "audio": base64.b64encode(pcm).decode()})


def stt_mode_for(language: LanguageCode | None) -> str:
    """Recognition mode for a language (SARVAM_STT_MODE; "auto" picks per language, unknown -> codemix)."""
    mode = get_sarvam_settings().stt_mode
    if mode != "auto":
        return mode
    return "transcribe" if language == "en" else "codemix"


def _realtime_url(language: LanguageCode | None, hints: ASRHints) -> str:
    s = get_sarvam_settings()
    code = to_sarvam(language) if language else "auto"
    params = {
        "language_code": "or-IN" if code == "od-IN" else code,  # the realtime API spells Odia or-IN
        "model": s.stt_model,
        "encoding": "linear16",
        "sample_rate": str(REALTIME_SAMPLE_RATE),
        "stream_type": s.stt_stream_type,
        "mode": stt_mode_for(language),
    }
    if hints.phrases and s.stt_model.startswith("saaras:v4"):
        params["keyterms"] = json.dumps([p[:64] for p in hints.phrases[:MAX_KEYTERMS]], ensure_ascii=False)
    base = s.base_url.replace("https://", "wss://", 1).replace("http://", "ws://", 1)
    return f"{base}{REALTIME_PATH}?{urlencode(params)}"


async def _realtime_connect(url: str, key: str) -> ClientConnection:
    try:
        return await connect(
            url, additional_headers={"api-subscription-key": key}, open_timeout=10, max_size=2**20
        )
    except InvalidStatus as exc:
        status = exc.response.status_code
        if status in (401, 403):
            raise ProviderError(
                "auth", f"Sarvam realtime rejected the key ({status})", provider=PROVIDER
            ) from exc
        if status == 429:
            raise ProviderError("rate_limited", "Sarvam realtime rate limit", provider=PROVIDER) from exc
        raise ProviderError(
            "transient", f"Sarvam realtime handshake failed ({status})", provider=PROVIDER
        ) from exc
    except (OSError, TimeoutError, InvalidHandshake) as exc:
        raise ProviderError(
            "transient", "Could not reach Sarvam realtime speech-to-text", provider=PROVIDER
        ) from exc


def _realtime_error(code: str, status: object) -> ProviderError:
    detail = f"Sarvam realtime error ({code})"
    if code == "invalid_subscription_key" or status in (401, 403):
        return ProviderError("auth", detail, provider=PROVIDER)
    if code in ("invalid_request", "invalid_model"):
        return ProviderError("unsupported", detail, provider=PROVIDER)
    return ProviderError("transient", detail, provider=PROVIDER)


def _closed_error(code: int | None) -> ProviderError:
    if code == 4000:  # beta not enabled for the account, or a parameter it rejects
        return ProviderError(
            "unsupported", "Sarvam realtime speech-to-text is not enabled for this account", provider=PROVIDER
        )
    if code == 1003:
        return ProviderError("rate_limited", "Sarvam realtime: rate limit or quota", provider=PROVIDER)
    return ProviderError("transient", f"Sarvam realtime connection closed ({code})", provider=PROVIDER)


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
