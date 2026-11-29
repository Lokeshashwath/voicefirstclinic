"""WebSocket protocol for live translation (synchronous TestClient in its own event loop)."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.core.email import memory_outbox
from tests.conftest import STRONG_PASSWORD, token_from_last_email

API = "/api/v1"
ONE_SECOND_PCM = b"\x01\x00" * 16000


def _reset_loop_bound_clients() -> None:
    """DB engine and Redis client are bound to the loop that created them; TestClient uses its own."""
    from app.core import db, redis

    db.get_engine.cache_clear()
    db.get_sessionmaker.cache_clear()
    redis.get_redis.cache_clear()


@pytest.fixture
def client(app: Any) -> Iterator[TestClient]:
    _reset_loop_bound_clients()
    with TestClient(app) as c:
        yield c
    _reset_loop_bound_clients()


def _login(c: TestClient) -> dict[str, str]:
    email = f"ws.{uuid.uuid4().hex[:10]}@example.com"
    r = c.post(
        f"{API}/auth/register",
        json={
            "full_name": "Dr WS",
            "email": email,
            "password": STRONG_PASSWORD,
            "organization_name": "WS Clinic",
        },
    )
    assert r.status_code == 202
    c.post(f"{API}/auth/verify-email", json={"token": token_from_last_email(email)})
    token = c.post(f"{API}/auth/login", json={"email": email, "password": STRONG_PASSWORD}).json()[
        "access_token"
    ]
    memory_outbox.clear()
    return {"Authorization": f"Bearer {token}"}


def _ready_session(c: TestClient, headers: dict[str, str], **body: Any) -> str:
    sid = c.post(
        f"{API}/translation/sessions", headers=headers, json={"doctor_language": "en", **body}
    ).json()["id"]
    c.post(
        f"{API}/translation/sessions/{sid}/consent",
        headers=headers,
        json={"granted": True, "language_presented": "kn"},
    )
    return str(sid)


def _ticket_url(c: TestClient, headers: dict[str, str], sid: str) -> str:
    return str(c.post(f"{API}/translation/sessions/{sid}/ws-ticket", headers=headers).json()["url"])


def _until(ws: Any, kind: str) -> dict[str, Any]:
    for _ in range(10):
        msg: dict[str, Any] = ws.receive_json()
        if msg["type"] == kind:
            return msg
        assert msg["type"] != "error", msg
    raise AssertionError(f"no {kind} message")


def test_voice_turn_over_websocket(client: TestClient) -> None:
    headers = _login(client)
    sid = _ready_session(client, headers)  # patient language auto-detected
    with client.websocket_connect(_ticket_url(client, headers, sid)) as ws:
        ready = ws.receive_json()
        assert (
            ready["type"] == "session.ready" and ready["consent_missing"] == [] and ready["is_mock"] is True
        )

        ws.send_json({"type": "turn.start", "speaker_role": "patient", "mock_transcript": "ನನಗೆ ಜ್ವರ ಇದೆ"})
        assert ws.receive_json()["type"] == "turn.started"
        for i in range(0, len(ONE_SECOND_PCM), 1280):  # 40 ms frames, like the browser
            ws.send_bytes(ONE_SECOND_PCM[i : i + 1280])
        ws.send_json({"type": "turn.end"})

        transcript = _until(ws, "transcript.final")["transcript"]
        assert transcript["text"] == "ನನಗೆ ಜ್ವರ ಇದೆ" and transcript["language"] == "kn"
        assert transcript["duration_ms"] == 1000
        translation = _until(ws, "translation.final")["translation"]
        assert translation["translated_text"] == "I have a fever" and translation["target_language"] == "en"
        tts = _until(ws, "tts.ready")
        audio = client.get(tts["audio_url"], headers=headers)
        assert audio.status_code == 200 and audio.content[:4] == b"RIFF"  # mock TTS returns WAV

        # Doctor replies by typed text; it goes back in the patient's detected language
        ws.send_json({"type": "text", "speaker_role": "doctor", "text": "How many days?"})
        reply = _until(ws, "translation.final")["translation"]
        assert reply["target_language"] == "kn" and reply["translated_text"] == "ಎಷ್ಟು ದಿನಗಳಿಂದ?"


def test_short_turn_pause_and_bad_messages(client: TestClient) -> None:
    headers = _login(client)
    sid = _ready_session(client, headers, patient_language="kn")
    with client.websocket_connect(_ticket_url(client, headers, sid)) as ws:
        ws.receive_json()
        ws.send_json({"type": "turn.start", "speaker_role": "doctor"})
        ws.receive_json()
        ws.send_bytes(b"\x00\x00" * 1600)  # 100 ms
        ws.send_json({"type": "turn.end"})
        assert ws.receive_json()["code"] == "turn_too_short"

        ws.send_json({"type": "turn.start", "speaker_role": "nurse"})
        assert ws.receive_json()["code"] == "bad_message"

        ws.send_json({"type": "session.pause"})
        assert ws.receive_json() == {"type": "session.status", "status": "paused"}
        ws.send_json({"type": "turn.start", "speaker_role": "doctor"})
        assert ws.receive_json()["code"] == "session_paused"
        ws.send_json({"type": "ping"})
        assert ws.receive_json() == {"type": "pong"}


def test_ticket_is_required_single_use_and_origin_checked(client: TestClient) -> None:
    headers = _login(client)
    sid = _ready_session(client, headers, patient_language="kn")

    with (
        pytest.raises(WebSocketDisconnect) as exc,
        client.websocket_connect(f"{API}/ws/translation/{sid}?ticket=forged"),
    ):
        pass
    assert exc.value.code == 4401

    url = _ticket_url(client, headers, sid)
    with (
        pytest.raises(WebSocketDisconnect),
        client.websocket_connect(url, headers={"origin": "https://evil.example"}),
    ):
        pass

    url = _ticket_url(client, headers, sid)
    with client.websocket_connect(url) as ws:
        assert ws.receive_json()["type"] == "session.ready"
    with pytest.raises(WebSocketDisconnect), client.websocket_connect(url):  # replayed ticket
        pass


def test_a_ticket_opens_only_its_own_session(client: TestClient) -> None:
    """Tenant isolation over the socket: B's valid ticket cannot open A's session."""
    a = _login(client)
    a_sid = _ready_session(client, a, patient_language="kn")
    b = _login(client)  # a second clinic
    b_sid = _ready_session(client, b, patient_language="kn")
    assert client.post(f"{API}/translation/sessions/{a_sid}/ws-ticket", headers=b).status_code == 404
    b_ticket = _ticket_url(client, b, b_sid).split("ticket=")[1]
    with (
        pytest.raises(WebSocketDisconnect) as exc,
        client.websocket_connect(f"{API}/ws/translation/{a_sid}?ticket={b_ticket}"),
    ):
        pass
    assert exc.value.code == 4401


def _collect_until(ws: Any, kind: str, limit: int = 40) -> list[dict[str, Any]]:
    seen: list[dict[str, Any]] = []
    for _ in range(limit):
        msg: dict[str, Any] = ws.receive_json()
        assert msg["type"] != "error", msg
        seen.append(msg)
        if msg["type"] == kind:
            return seen
    raise AssertionError(f"no {kind} message")


def test_live_captions_stream_while_speaking(client: TestClient) -> None:
    """Hands-free + live captions: partial text while speaking, then the turn is translated without a second
    recognition pass; the speaker still comes from the detected language."""
    headers = _login(client)
    sid = _ready_session(client, headers)  # patient language on auto-detect
    with client.websocket_connect(_ticket_url(client, headers, sid)) as ws:
        assert ws.receive_json()["live_captions"] is True
        ws.send_json({"type": "turn.start", "speaker_role": "auto", "stream": True,
                      "mock_transcript": "ನನಗೆ ಮೂರು ದಿನಗಳಿಂದ ಜ್ವರ ಇದೆ"})  # fmt: skip
        started = ws.receive_json()
        assert started["type"] == "turn.started" and started["streaming"] is True
        pcm = ONE_SECOND_PCM + ONE_SECOND_PCM[:16000]  # 1.5 s
        for i in range(0, len(pcm), 1280):
            ws.send_bytes(pcm[i : i + 1280])
        first = _until(ws, "transcript.partial")  # arrives before the turn ends
        assert first["text"] == "ನನಗೆ" and first["turn_id"] == started["turn_id"]
        ws.send_json({"type": "turn.end"})

        seen = _collect_until(ws, "translation.final")
        transcript = next(m for m in seen if m["type"] == "transcript.final")["transcript"]
        assert transcript["text"] == "ನನಗೆ ಮೂರು ದಿನಗಳಿಂದ ಜ್ವರ ಇದೆ" and transcript["language"] == "kn"
        assert transcript["speaker_role"] == "patient" and transcript["speaker_attribution"] == "language"
        assert transcript["input_mode"] == "voice" and transcript["duration_ms"] == 1500
        partials = [m["text"] for m in [first, *seen] if m["type"] == "transcript.partial"]
        assert partials == sorted(partials, key=len)  # captions only grow


def test_live_captions_fall_back_when_streaming_is_refused(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The provider refuses to stream (e.g. account not enabled): the client is told once, and the turn is still
    translated from the buffered audio; nothing said is lost."""
    from app.ai.adapters.mock import MockASR
    from app.ai.interfaces import ProviderError

    async def refuse(self: Any, frames: Any, language: Any, hints: Any) -> Any:
        raise ProviderError("unsupported", "streaming not enabled", provider="mock")
        yield  # pragma: no cover - makes this an async generator

    monkeypatch.setattr(MockASR, "stream", refuse)
    headers = _login(client)
    sid = _ready_session(client, headers, patient_language="kn")
    with client.websocket_connect(_ticket_url(client, headers, sid)) as ws:
        ws.receive_json()
        ws.send_json(
            {"type": "turn.start", "speaker_role": "patient", "stream": True, "mock_transcript": "ನನಗೆ ಜ್ವರ ಇದೆ"}
        )
        assert ws.receive_json()["type"] == "turn.started"
        for i in range(0, len(ONE_SECOND_PCM), 1280):
            ws.send_bytes(ONE_SECOND_PCM[i : i + 1280])
        ws.send_json({"type": "turn.end"})
        seen = _collect_until(ws, "translation.final")
        assert any(m["type"] == "live.unavailable" for m in seen)
        translation = seen[-1]["translation"]
        assert translation["translated_text"] == "I have a fever"


def test_button_turns_stream_in_the_selected_sides_language(client: TestClient) -> None:
    """A speaker button names the side, so recognition uses that side's language, as without live captions."""
    headers = _login(client)
    sid = _ready_session(client, headers, patient_language="kn")
    with client.websocket_connect(_ticket_url(client, headers, sid)) as ws:
        ws.receive_json()
        ws.send_json({"type": "turn.start", "speaker_role": "patient", "stream": True})
        assert ws.receive_json()["streaming"] is True
        for i in range(0, len(ONE_SECOND_PCM), 1280):
            ws.send_bytes(ONE_SECOND_PCM[i : i + 1280])
        ws.send_json({"type": "turn.end"})
        transcript = next(
            m for m in _collect_until(ws, "translation.final") if m["type"] == "transcript.final"
        )["transcript"]
        assert transcript["text"].startswith("[MOCK ASR kn]") and transcript["language"] == "kn"


def test_one_hands_free_turn_with_both_speakers_becomes_two_turns(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The patient answers within a third of a second of the doctor: the voice detector hears one turn. The
    server cuts it at the pause, recognises each piece, and gives each language its own speaker."""
    import math
    from array import array

    from app.ai.adapters.mock import MockASR
    from app.ai.interfaces import ASRResult, ProviderMeta

    async def per_piece(self: Any, audio: Any, language: Any, hints: Any) -> ASRResult:
        # Pieces are recognised at the same time: answer by the piece (its length), not by call order
        patient = audio.duration_ms < 1800
        text, lang = ("ನನಗೆ ಗಂಟಲು ನೋವು ಇದೆ", "kn") if patient else ("How long have you been feeling this?", "en")
        meta = ProviderMeta(provider="mock", model="mock-asr", is_mock=True)
        return ASRResult(meta=meta, text=text, language=lang, language_confidence=0.99)

    monkeypatch.setattr(MockASR, "transcribe", per_piece)

    def tone(ms: int) -> bytes:
        n = 16 * ms
        return array("h", (int(6000 * math.sin(2 * math.pi * 220 * i / 16000)) for i in range(n))).tobytes()

    pcm = tone(1500) + b"\x00\x00" * (16 * 350) + tone(2000)
    headers = _login(client)
    sid = _ready_session(client, headers)  # auto-detect
    with client.websocket_connect(_ticket_url(client, headers, sid)) as ws:
        ws.receive_json()
        ws.send_json({"type": "turn.start", "speaker_role": "auto"})
        first_id = ws.receive_json()["turn_id"]
        for i in range(0, len(pcm), 1280):
            ws.send_bytes(pcm[i : i + 1280])
        ws.send_json({"type": "turn.end"})
        seen = _collect_until(ws, "translation.final")
        seen += _collect_until(ws, "translation.final")
    finals = [m for m in seen if m["type"] == "transcript.final"]
    assert [(m["transcript"]["speaker_role"], m["transcript"]["language"]) for m in finals] == [
        ("patient", "kn"),
        ("doctor", "en"),
    ]
    assert finals[0]["turn_id"] == first_id and finals[1]["turn_id"] != first_id
    assert any(m["type"] == "turn.started" and m["turn_id"] == finals[1]["turn_id"] for m in seen)
    assert sum(m["transcript"]["duration_ms"] for m in finals) == 3850  # the whole turn, nothing lost


def test_results_arrive_as_soon_as_each_exists(client: TestClient) -> None:
    """What was said first, then the translation (meaning check still running), then the check's result; the
    voice is made alongside the check, not after it."""
    headers = _login(client)
    sid = _ready_session(client, headers, patient_language="kn")
    with client.websocket_connect(_ticket_url(client, headers, sid)) as ws:
        ws.receive_json()
        ws.send_json({"type": "text", "speaker_role": "patient", "text": "ನನಗೆ ಜ್ವರ ಇದೆ"})
        seen: list[dict[str, Any]] = []
        for _ in range(12):
            msg = ws.receive_json()
            assert msg["type"] != "error", msg
            seen.append(msg)
            if {"translation.update", "tts.ready"} <= {m["type"] for m in seen}:
                break
    kinds = [m["type"] for m in seen if m["type"] != "turn.processing"]
    assert (
        kinds.index("transcript.final") < kinds.index("translation.final") < kinds.index("translation.update")
    )
    first = next(m for m in seen if m["type"] == "translation.final")
    update = next(m for m in seen if m["type"] == "translation.update")
    assert first["checking"] is True and first["translation"]["back_translation"] is None
    assert update["translation"]["id"] == first["translation"]["id"]
    assert update["translation"]["back_translation"]  # the meaning check filled in the confidence


def test_natural_speech_is_tidied_after_the_turn_and_the_heard_line_kept(client: TestClient) -> None:
    """Fillers and stumbles come out in the background (checked in code); the original stays as heard."""
    headers = _login(client)
    sid = _ready_session(client, headers, patient_language="kn")
    heard = "umm I I have, uh, fever since three days"
    with client.websocket_connect(_ticket_url(client, headers, sid)) as ws:
        ws.receive_json()
        ws.send_json({"type": "text", "speaker_role": "doctor", "text": heard})
        cleaned = None
        for _ in range(15):
            msg = ws.receive_json()
            assert msg["type"] != "error", msg
            if msg["type"] == "transcript.cleaned":
                cleaned = msg
                break
    assert cleaned is not None
    assert cleaned["transcript"]["text"] == heard  # never overwritten
    assert cleaned["transcript"]["clean_text"] == "I have, fever since three days"
    saved = client.get(f"{API}/translation/sessions/{sid}/transcript", headers=headers).json()
    assert saved[0]["transcript"]["clean_text"] == "I have, fever since three days"
    assert saved[0]["transcript"]["text"] == heard


def test_clean_speech_makes_no_tidy_call(client: TestClient) -> None:
    headers = _login(client)
    sid = _ready_session(client, headers, patient_language="kn")
    with client.websocket_connect(_ticket_url(client, headers, sid)) as ws:
        ws.receive_json()
        ws.send_json({"type": "text", "speaker_role": "doctor", "text": "How many days have you had fever?"})
        kinds = []
        for _ in range(10):
            msg = ws.receive_json()
            kinds.append(msg["type"])
            if msg["type"] == "tts.ready":
                break
    assert "transcript.cleaned" not in kinds
    saved = client.get(f"{API}/translation/sessions/{sid}/transcript", headers=headers).json()
    assert saved[0]["transcript"]["clean_text"] is None
