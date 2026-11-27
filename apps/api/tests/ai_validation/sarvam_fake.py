"""Fake Sarvam API (httpx.MockTransport) with responses shaped like the documented API.

Used by unit tests and the shared contract suite so the Sarvam adapter is exercised without network
or credentials. Live calls run only with RUN_LIVE_AI_TESTS=1 and a real SARVAM_API_KEY.
"""

from __future__ import annotations

import base64
import io
import json
import wave
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.ai.adapters.sarvam import client as sarvam_client


def _wav(ms: int = 300, rate: int = 24000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * int(rate * ms / 1000))
    return buf.getvalue()


@dataclass
class FakeSarvam:
    requests: list[httpx.Request] = field(default_factory=list)
    transcript: str = "ನನಗೆ ಮೂರು ದಿನದಿಂದ ಜ್ವರ ಇದೆ"
    detected_language: str = "kn-IN"
    translations: dict[str, str] = field(default_factory=dict)
    fail_with: tuple[int, dict[str, Any]] | None = None

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.fail_with:
            status, body = self.fail_with
            return httpx.Response(status, json=body)
        path = request.url.path
        if path == "/speech-to-text":
            body = request.content.decode("latin-1")
            auto = 'name="language_code"\r\n\r\nunknown' in body
            return httpx.Response(
                200,
                json={
                    "request_id": "req_stt",
                    "transcript": self.transcript,
                    "language_code": self.detected_language,
                    **({"language_probability": 0.93} if auto else {}),
                },
            )
        if path == "/text-lid":
            text = json.loads(request.content)["input"]
            code = (
                "kn-IN"
                if any("ಀ" <= c <= "೿" for c in text)
                else ("hi-IN" if any("ऀ" <= c <= "ॿ" for c in text) else "en-IN")
            )
            return httpx.Response(
                200, json={"request_id": "req_lid", "language_code": code, "script_code": "Knda"}
            )
        if path == "/translate":
            payload = json.loads(request.content)
            out = self.translations.get(
                payload["input"], f"<{payload['target_language_code']}> {payload['input']}"
            )
            return httpx.Response(
                200,
                json={
                    "request_id": "req_mt",
                    "translated_text": out,
                    "source_language_code": payload["source_language_code"],
                },
            )
        if path == "/text-to-speech":
            payload = json.loads(request.content)
            audio = _wav() if payload.get("output_audio_codec") == "wav" else b"ID3fake-mp3-bytes"
            return httpx.Response(
                200, json={"request_id": "req_tts", "audios": [base64.b64encode(audio).decode()]}
            )
        return httpx.Response(404, json={"error": {"code": "not_found_error", "message": "x"}})


@contextmanager
def fake_sarvam(**kwargs: Any) -> Iterator[FakeSarvam]:
    fake = FakeSarvam(**kwargs)
    settings = sarvam_client.get_sarvam_settings()
    original_factory, original_key = sarvam_client.transport_factory, settings.api_key
    sarvam_client.transport_factory = lambda: httpx.MockTransport(fake.handler)
    settings.api_key = "test-key-not-real"
    try:
        yield fake
    finally:
        sarvam_client.transport_factory = original_factory
        settings.api_key = original_key
