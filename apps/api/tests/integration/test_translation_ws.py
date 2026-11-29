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
