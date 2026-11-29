"""Sarvam realtime speech-to-text (live captions) against a local fake of the documented WebSocket protocol."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from websockets.asyncio.server import ServerConnection, serve

from app.ai.adapters.sarvam import SarvamASR
from app.ai.adapters.sarvam import client as sarvam_client
from app.ai.interfaces import ASRHints, ProviderError

Handler = Callable[[ServerConnection], Awaitable[None]]


@asynccontextmanager
async def fake_realtime(handler: Handler) -> AsyncIterator[dict[str, Any]]:
    seen: dict[str, Any] = {}

    async def wrapped(conn: ServerConnection) -> None:
        assert conn.request is not None
        seen["path"] = urlparse(conn.request.path).path
        seen["query"] = {k: v[0] for k, v in parse_qs(urlparse(conn.request.path).query).items()}
        seen["key"] = conn.request.headers.get("api-subscription-key")
        await handler(conn)

    settings = sarvam_client.get_sarvam_settings()
    original = settings.base_url, settings.api_key
    async with serve(wrapped, "127.0.0.1", 0) as server:
        port = next(iter(server.sockets)).getsockname()[1]
        settings.base_url, settings.api_key = f"http://127.0.0.1:{port}", "test-key-not-real"
        try:
            yield seen
        finally:
            settings.base_url, settings.api_key = original


async def _frames(seconds: float) -> AsyncIterator[bytes]:
    pcm = b"\x01\x00" * int(16000 * seconds)
    for i in range(0, len(pcm), 1280):  # 40 ms, like the browser
        yield pcm[i : i + 1280]


async def _speaks_kannada(conn: ServerConnection) -> None:
    await conn.send(json.dumps({"event": "session.begin", "request_id": "r1", "config": {}}))
    audio = 0
    async for raw in conn:
        msg = json.loads(raw)
        if msg["event"] == "audio_input":
            audio += 1
            if audio == 3:
                await conn.send(
                    json.dumps(
                        {
                            "event": "transcript.partial",
                            "utterance_idx": 0,
                            "text": "ನನಗೆ",
                            "language": "kn-IN",
                        }
                    )
                )
        elif msg["event"] == "end":
            await conn.send(json.dumps({"event": "transcript.final", "utterance_idx": 0, "text": "ನನಗೆ ಜ್ವರ ಇದೆ",
                                        "language": "kn-IN", "language_confidence": 0.93}))  # fmt: skip
            await conn.send(json.dumps({"event": "session.end", "request_id": "r1", "audio_duration_s": 1.0}))
            await conn.close()
            return


async def test_partials_then_one_final_with_language_and_billed_audio() -> None:
    async with fake_realtime(_speaks_kannada) as seen:
        events = [e async for e in SarvamASR().stream(_frames(1.0), None, ASRHints(phrases=["Paracetamol"]))]
    assert seen["path"] == "/speech-to-text-realtime/ws"
    assert seen["key"] == "test-key-not-real"
    assert seen["query"]["language_code"] == "auto" and seen["query"]["model"] == "saaras:v4"
    assert seen["query"]["sample_rate"] == "16000" and seen["query"]["encoding"] == "linear16"
    assert "Paracetamol" in seen["query"]["keyterms"]
    partials = [e for e in events if not e.is_final]
    assert partials[0].text == "ನನಗೆ" and partials[0].language == "kn"
    final = events[-1]
    assert final.is_final and final.text == "ನನಗೆ ಜ್ವರ ಇದೆ"
    assert final.language == "kn" and final.language_confidence == pytest.approx(0.93)
    assert final.usage is not None and final.usage.input_units == 1000
    assert final.meta is not None and final.meta.provider == "sarvam" and not final.meta.is_mock
    assert sum(e.is_final for e in events) == 1


async def test_a_pause_splits_the_turn_and_the_parts_are_joined() -> None:
    async def two_utterances(conn: ServerConnection) -> None:
        async for raw in conn:
            if json.loads(raw)["event"] == "end":
                for i, text in enumerate(["ಮೂರು ದಿನಗಳಿಂದ", "ಜ್ವರ ಇದೆ"]):
                    await conn.send(json.dumps({"event": "transcript.final", "utterance_idx": i, "text": text,
                                                "language": "kn-IN", "language_confidence": 0.9}))  # fmt: skip
                await conn.send(json.dumps({"event": "session.end", "audio_duration_s": 2.0}))
                await conn.close()
                return

    async with fake_realtime(two_utterances):
        events = [e async for e in SarvamASR().stream(_frames(2.0), "kn", ASRHints())]
    assert events[-1].text == "ಮೂರು ದಿನಗಳಿಂದ ಜ್ವರ ಇದೆ" and events[-1].language == "kn"


async def test_account_not_enabled_is_unsupported() -> None:
    async def refuse(conn: ServerConnection) -> None:
        await conn.close(4000, "beta access not enabled")

    async with fake_realtime(refuse):
        with pytest.raises(ProviderError) as err:
            [e async for e in SarvamASR().stream(_frames(1.0), None, ASRHints())]
    assert err.value.kind == "unsupported"


async def test_fatal_error_event_maps_to_provider_error() -> None:
    async def bad_key(conn: ServerConnection) -> None:
        await conn.send(json.dumps({"event": "error", "code": "invalid_subscription_key", "is_fatal": True,
                                    "message": "invalid", "status_code": 401}))  # fmt: skip
        await conn.close(1003)

    async with fake_realtime(bad_key):
        with pytest.raises(ProviderError) as err:
            [e async for e in SarvamASR().stream(_frames(0.5), None, ASRHints())]
    assert err.value.kind == "auth"
