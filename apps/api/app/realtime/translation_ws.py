"""WebSocket gateway for live translation (ADR-0008, protocol in API_DOCUMENTATION.md).

Client -> server: binary PCM16LE mono 16 kHz frames for the current turn, plus JSON control messages
  {"type":"turn.start","speaker_role":"patient"|"doctor"|"auto","language":"kn"|null,"stream":true|false},
  {"type":"turn.end"},
  ("auto" = hands-free: the speaker is inferred from the detected language; see service.hands_free_check)
  ("stream" = live captions: frames go to streaming speech recognition as they arrive; ADR-0019)
  {"type":"turn.cancel"}, {"type":"text","speaker_role":..,"text":..},
  {"type":"session.pause"|"session.resume"},
  {"type":"ping"}
Server -> client: session.ready, turn.started, transcript.partial (live captions), turn.processing,
  transcript.final, translation.final, tts.ready, live.unavailable, error, session.status, pong

Auth: one-time 60 s ticket from POST /translation/sessions/{id}/ws-ticket (no tokens in URLs or logs).
Turns are processed sequentially in the background so audio capture of the next turn never blocks.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

import structlog
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy import select

from app.ai.interfaces import AudioInput, ProviderError
from app.ai.registry import get_routing
from app.core.config import get_settings
from app.core.db import get_sessionmaker, set_tenant
from app.core.errors import AppError, ProviderUnavailable
from app.core.redis import get_redis
from app.modules.audit.service import audit
from app.modules.translation import service, tidy
from app.modules.users.models import User

router = APIRouter()
log = structlog.get_logger(__name__)

SAMPLE_RATE = 16000
MAX_TURN_BYTES = service.MAX_TURN_AUDIO_MS * SAMPLE_RATE * 2 // 1000
MIN_TURN_BYTES = int(0.3 * SAMPLE_RATE * 2)  # 300 ms


class _Connection:
    def __init__(self, ws: WebSocket, user_id: uuid.UUID, org_id: uuid.UUID, session_id: uuid.UUID) -> None:
        self.ws = ws
        self.user_id = user_id
        self.org_id = org_id
        self.session_id = session_id
        self.buffer = bytearray()
        self.in_turn = False
        self.speaker: str | None = None
        self.language: str | None = None
        self.mock_transcript: str | None = None
        self.turn_id = 0  # the turn being recorded (or the last one)
        self.last_id = 0  # every turn id comes from here; a split hands-free turn takes extra ids
        self.lock = asyncio.Lock()
        self.tasks: set[asyncio.Task[None]] = set()
        self.send_lock = asyncio.Lock()
        # Live captions: whether streaming recognition is offered, and the current turn's stream
        self.live_ok = False
        self.queue: asyncio.Queue[bytes | None] | None = None
        self.caption: asyncio.Task[service.StreamedTranscript | None] | None = None

    async def send(self, payload: dict[str, Any]) -> None:
        async with self.send_lock:
            with contextlib.suppress(RuntimeError, WebSocketDisconnect):
                await self.ws.send_json(payload)

    async def error(
        self, code: str, message: str, *, retryable: bool = False, turn_id: int | None = None
    ) -> None:
        await self.send(
            {"type": "error", "code": code, "message": message, "retryable": retryable, "turn_id": turn_id}
        )

    def spawn(self, coro: Any) -> None:
        task = asyncio.create_task(coro)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    def new_id(self) -> int:
        self.last_id += 1
        return self.last_id

    async def run_turn(self, turn_id: int, turn: service.TurnInput) -> None:
        async with self.lock:  # strict turn order, one pipeline at a time per connection
            await self.process(turn_id, turn)

    async def run_by_language(self, turn_id: int, turn: service.TurnInput) -> None:
        """Hands-free voice turn: split where the language changes, so each speaker gets their own turn."""
        assert turn.audio is not None
        async with self.lock:
            await self.send({"type": "turn.processing", "turn_id": turn_id})
            try:
                async with get_sessionmaker()() as db:
                    await set_tenant(db, self.org_id)
                    ts = await service.get_session(db, self.org_id, self.session_id)
                    pieces = await service.recognise_by_language(
                        db, ts, self.user_id, turn.audio, mock_transcript=turn.mock_transcript
                    )
                    await db.commit()  # usage records
            except AppError as exc:
                await self.error(
                    exc.code, exc.detail, retryable=isinstance(exc, ProviderUnavailable), turn_id=turn_id
                )
                return
            except Exception:
                log.exception("translation_split_failed")
                await self.error(
                    "internal_error",
                    "Something went wrong with this turn. Please try again.",
                    retryable=True,
                    turn_id=turn_id,
                )
                return
            if not pieces:
                await self.error(
                    "no_speech",
                    "No speech was recognised. Please speak again, closer to the microphone.",
                    turn_id=turn_id,
                )
                return
            for index, (audio, transcript) in enumerate(pieces):
                piece_id = turn_id if index == 0 else self.new_id()
                if index:
                    await self.send({"type": "turn.started", "turn_id": piece_id, "speaker_role": "auto"})
                await self.process(
                    piece_id,
                    service.TurnInput(speaker_role="auto", audio=audio, streamed=transcript),
                )

    async def process(self, turn_id: int, turn: service.TurnInput) -> None:
        """One turn through the pipeline; the caller holds ``self.lock``."""
        await self.send({"type": "turn.processing", "turn_id": turn_id})
        sent: set[str] = set()

        async def emit(kind: str, payload: dict[str, Any]) -> None:
            """Each result goes to the browser the moment it exists (the turn is still saved as a whole)."""
            message = {"transcript": "transcript.final", "translation": "translation.final"}.get(
                kind, "translation.update"
            )
            await self.send({"type": message, "turn_id": turn_id, **payload})
            sent.add(kind)

        try:
            async with get_sessionmaker()() as db:
                await set_tenant(db, self.org_id)
                ts = await service.get_session(db, self.org_id, self.session_id)
                out = await service.process_turn(db, ts, self.user_id, turn, emit=emit)
                await audit(
                    db,
                    action="translation.turn",
                    organization_id=self.org_id,
                    actor_user_id=self.user_id,
                    resource_type="translation_session",
                    resource_id=ts.id,
                    patient_id=ts.patient_id,
                    metadata={
                        "mode": "voice_ws" if turn.audio else "text_ws",
                        "speaker": out.transcript.speaker_role,
                        "speaker_attribution": out.transcript.speaker_attribution,
                    },
                )
                await db.commit()
        except AppError as exc:
            await self.error(
                exc.code, exc.detail, retryable=isinstance(exc, ProviderUnavailable), turn_id=turn_id
            )
            return
        except Exception:  # never leak internals; log and tell the user
            log.exception("translation_turn_failed")
            await self.error(
                "internal_error",
                "Something went wrong with this turn. Please try again.",
                retryable=True,
                turn_id=turn_id,
            )
            return
        if "transcript" not in sent:
            await self.send(
                {
                    "type": "transcript.final",
                    "turn_id": turn_id,
                    "transcript": out.transcript.model_dump(mode="json"),
                }
            )
        if out.translation and "translation" not in sent:
            await self.send(
                {
                    "type": "translation.final",
                    "turn_id": turn_id,
                    "translation": out.translation.model_dump(mode="json"),
                    "latency_ms": out.latency_ms,
                }
            )
        if out.audio_url and out.translation:
            await self.send(
                {
                    "type": "tts.ready",
                    "turn_id": turn_id,
                    "translation_id": str(out.translation.id),
                    "audio_url": out.audio_url,
                    "speaker_role": out.transcript.speaker_role,
                }
            )
        elif out.tts_error:
            await self.error("tts_unavailable", out.tts_error, retryable=True, turn_id=turn_id)
        if get_settings().transcript_tidy and tidy.needs_tidy(out.transcript.text):
            self.spawn(self.tidy(turn_id, out.transcript.id))  # never holds up the next turn

    async def tidy(self, turn_id: int, transcript_id: uuid.UUID) -> None:
        """Natural speech into clean text after the turn (tidy.py). A failure leaves the line as heard."""
        try:
            async with get_sessionmaker()() as db:
                await set_tenant(db, self.org_id)
                ts = await service.get_session(db, self.org_id, self.session_id)
                row = await service.get_transcript_row(db, self.org_id, transcript_id)
                cleaned = await tidy.tidy_transcript(db, ts, self.user_id, row)
                if row.clean_meta is not None:
                    await audit(
                        db,
                        action="translation.transcript_tidy",
                        organization_id=self.org_id,
                        actor_user_id=self.user_id,
                        resource_type="transcript",
                        resource_id=row.id,
                        patient_id=ts.patient_id,
                        metadata={
                            "status": row.clean_meta.get("status"),
                            "reason": row.clean_meta.get("reason"),
                        },
                    )
                await db.commit()
                out = service.transcript_out(row).model_dump(mode="json")
        except Exception as exc:  # the conversation goes on with the line as heard
            log.warning("transcript_tidy_failed", error_type=type(exc).__name__)
            return
        if cleaned:
            await self.send({"type": "transcript.cleaned", "turn_id": turn_id, "transcript": out})

    def stop_stream(self, *, cancel: bool) -> asyncio.Task[service.StreamedTranscript | None] | None:
        """End the current turn's audio stream; with cancel, also abandon its result."""
        task, self.caption = self.caption, None
        if self.queue is not None:
            self.queue.put_nowait(None)
            self.queue = None
        if task is not None and cancel:
            task.cancel()
        return task

    async def caption_turn(
        self,
        turn_id: int,
        queue: asyncio.Queue[bytes | None],
        role: str,
        language: str | None,
        mock: str | None,
    ) -> service.StreamedTranscript | None:
        """Streams one turn's audio to speech recognition and relays partial text; returns the final text, or
        None when streaming failed (the caller then processes the buffered audio the normal way)."""

        async def frames() -> AsyncIterator[bytes]:
            while (chunk := await queue.get()) is not None:
                yield chunk

        try:
            async with get_sessionmaker()() as db:
                await set_tenant(db, self.org_id)
                ts = await service.get_session(db, self.org_id, self.session_id)
                if language is None and role != "auto":  # recognise in the selected side's language
                    language = (
                        ts.doctor_language
                        if role == "doctor"
                        else None
                        if ts.auto_detect
                        else ts.patient_language
                    )
                final = None
                async for event in service.live_captions(
                    db, ts, self.user_id, frames(), language=language, mock_transcript=mock
                ):
                    if event.is_final:
                        final = event
                    elif event.text:
                        await self.send(
                            {
                                "type": "transcript.partial",
                                "turn_id": turn_id,
                                "text": event.text,
                                "language": event.language,
                            }
                        )
                await db.commit()  # the usage record
        except ProviderError as exc:
            log.warning("live_captions_failed", kind=exc.kind, provider=exc.provider)
            if exc.kind in ("unsupported", "auth"):  # will not work this session: stop offering it
                self.live_ok = False
                await self.send(
                    {
                        "type": "live.unavailable",
                        "message": "Live captions are not available. Each turn is translated when it ends.",
                    }
                )
            return None
        if final is None or final.meta is None:
            return None
        return service.StreamedTranscript(
            text=final.text,
            language=final.language,
            language_confidence=final.language_confidence,
            meta=final.meta,
        )

    async def finish_turn(
        self,
        turn_id: int,
        caption: asyncio.Task[service.StreamedTranscript | None] | None,
        turn: service.TurnInput,
    ) -> None:
        """Waits for the live transcript (if any), then runs the turn; falls back to recognising the audio."""
        streamed = None
        if caption is not None:
            try:
                streamed = await caption
            except Exception:
                log.exception("live_captions_error")
        if turn.speaker_role == "auto" and turn.audio is not None:
            # The live stream writes one language for the whole turn; when both people spoke in it, only
            # recognising the pieces separately tells them apart. Captions were for display only.
            await self.run_by_language(turn_id, turn)
            return
        turn.streamed = streamed
        await self.run_turn(turn_id, turn)


async def _authenticate(
    ws: WebSocket, session_id: uuid.UUID, ticket: str
) -> tuple[uuid.UUID, uuid.UUID] | None:
    origin = ws.headers.get("origin")
    settings = get_settings()
    if origin and origin not in settings.origins:
        return None
    raw = await get_redis().getdel(f"wsticket:{ticket}") if ticket else None
    if not raw:
        return None
    data = json.loads(raw)
    if data.get("session_id") != str(session_id):
        return None
    user_id, org_id = uuid.UUID(data["user_id"]), uuid.UUID(data["org_id"])
    async with get_sessionmaker()() as db:
        user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
        if user is None or user.status != "active" or user.organization_id != org_id:
            return None
    return user_id, org_id


@router.websocket("/ws/translation/{session_id}")
async def translation_socket(ws: WebSocket, session_id: uuid.UUID, ticket: str = "") -> None:
    auth = await _authenticate(ws, session_id, ticket)
    if auth is None:
        await ws.close(code=4401, reason="unauthorized")
        return
    await ws.accept()
    conn = _Connection(ws, auth[0], auth[1], session_id)
    structlog.contextvars.bind_contextvars(organization_id=str(conn.org_id), user_id=str(conn.user_id))

    async with get_sessionmaker()() as db:
        await set_tenant(db, conn.org_id)
        ts = await service.get_session(db, conn.org_id, session_id)
        paused = ts.status != "active"
        await conn.send(
            {
                "type": "session.ready",
                "session_id": str(ts.id),
                "status": ts.status,
                "doctor_language": ts.doctor_language,
                "patient_language": ts.patient_language,
                "auto_detect": ts.auto_detect,
                "consent_missing": await service.missing_consent(db, ts),
                "is_mock": get_routing().uses_mock(),
                "sample_rate": SAMPLE_RATE,
                "live_captions": await service.live_captions_available(db, ts, conn.user_id),
            }
        )
        conn.live_ok = ts.mode != "transcribe" and await service.live_captions_available(db, ts, conn.user_id)

    try:
        while True:
            message = await ws.receive()
            if message["type"] == "websocket.disconnect":
                break
            if message.get("bytes") is not None:
                if conn.in_turn and not paused:
                    conn.buffer.extend(message["bytes"])
                    if conn.queue is not None:
                        conn.queue.put_nowait(message["bytes"])
                    if len(conn.buffer) > MAX_TURN_BYTES:
                        conn.in_turn = False
                        conn.buffer.clear()
                        conn.stop_stream(cancel=True)
                        await conn.error(
                            "turn_too_long",
                            "Turns are limited to 60 seconds. Please speak again.",
                            turn_id=conn.turn_id,
                        )
                continue
            try:
                msg = json.loads(message.get("text") or "{}")
            except json.JSONDecodeError:
                await conn.error("bad_message", "Malformed message.")
                continue
            kind = msg.get("type")

            if kind == "ping":
                await conn.send({"type": "pong"})
            elif kind == "turn.start":
                if paused:
                    await conn.error("session_paused", "The session is paused. Resume to continue.")
                    continue
                role = msg.get("speaker_role")
                if role not in ("doctor", "patient", "auto"):
                    await conn.error("bad_message", "speaker_role must be 'doctor', 'patient' or 'auto'.")
                    continue
                language = None if role == "auto" else msg.get("language")  # auto: the language decides
                if language is not None and language not in get_settings().languages:
                    await conn.error("unsupported_language", f"Language '{language}' is not enabled.")
                    continue
                conn.turn_id = conn.new_id()
                conn.in_turn, conn.speaker, conn.language = True, role, language
                conn.mock_transcript = (
                    msg.get("mock_transcript") if not get_settings().is_production else None
                )
                conn.buffer.clear()
                conn.stop_stream(cancel=True)  # an unfinished earlier turn
                if msg.get("stream") and conn.live_ok:
                    conn.queue = asyncio.Queue()
                    conn.caption = asyncio.create_task(
                        conn.caption_turn(conn.turn_id, conn.queue, role, language, conn.mock_transcript)
                    )
                await conn.send(
                    {
                        "type": "turn.started",
                        "turn_id": conn.turn_id,
                        "speaker_role": role,
                        "streaming": conn.caption is not None,
                    }
                )
            elif kind == "turn.cancel":
                conn.in_turn = False
                conn.buffer.clear()
                conn.stop_stream(cancel=True)
            elif kind == "turn.end":
                if not conn.in_turn:
                    continue
                conn.in_turn = False
                pcm = bytes(conn.buffer)
                conn.buffer.clear()
                caption = conn.stop_stream(cancel=len(pcm) < MIN_TURN_BYTES)
                if len(pcm) < MIN_TURN_BYTES:
                    await conn.error(
                        "turn_too_short",
                        "No speech captured. Hold the button while speaking.",
                        turn_id=conn.turn_id,
                    )
                    continue
                conn.spawn(
                    conn.finish_turn(
                        conn.turn_id,
                        caption,
                        service.TurnInput(
                            speaker_role=conn.speaker,  # type: ignore[arg-type]
                            audio=AudioInput(data=pcm, encoding="pcm16", sample_rate_hz=SAMPLE_RATE),
                            language=conn.language,
                            mock_transcript=conn.mock_transcript,
                        ),
                    )
                )
            elif kind == "text":
                role, content = msg.get("speaker_role"), (msg.get("text") or "").strip()
                if role not in ("doctor", "patient", "auto") or not content or len(content) > 2000:
                    await conn.error("bad_message", "Send speaker_role and 1-2000 characters of text.")
                    continue
                conn.turn_id = conn.new_id()
                conn.spawn(
                    conn.run_turn(
                        conn.turn_id,
                        service.TurnInput(
                            speaker_role=role,
                            text=content,
                            language=None if role == "auto" else msg.get("language"),
                        ),
                    )
                )
            elif kind in ("session.pause", "session.resume"):
                new_status = "paused" if kind == "session.pause" else "active"
                async with get_sessionmaker()() as db:
                    await set_tenant(db, conn.org_id)
                    ts = await service.get_session(db, conn.org_id, session_id, for_update=True)
                    try:
                        await service.set_status(db, ts, new_status)  # type: ignore[arg-type]
                    except AppError as exc:
                        await conn.error(exc.code, exc.detail)
                        continue
                    await db.commit()
                paused = new_status == "paused"
                conn.in_turn = False
                conn.buffer.clear()
                conn.stop_stream(cancel=True)
                await conn.send({"type": "session.status", "status": new_status})
            else:
                await conn.error("bad_message", f"Unknown message type: {kind!r}")
    except WebSocketDisconnect:
        pass
    finally:
        conn.stop_stream(cancel=True)  # a turn still being spoken is dropped, as without live captions
        # Let in-flight turns finish persisting (their sends are no-ops once closed).
        if conn.tasks:
            await asyncio.gather(*conn.tasks, return_exceptions=True)
