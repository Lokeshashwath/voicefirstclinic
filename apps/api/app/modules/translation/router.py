"""Live translation REST API (standalone-capable: no patient or EHR required)."""

import json
import secrets
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, Request, Response, UploadFile, status

from app.ai.interfaces import AudioInput, Capability
from app.ai.registry import get_provider, get_routing
from app.core.config import get_settings
from app.core.deps import CurrentUser, TenantSession, require
from app.core.errors import AppError
from app.core.languages import LANGUAGE_NAMES, RTL_LANGUAGES, Language, has_voice
from app.core.redis import get_redis
from app.modules.audit.service import audit
from app.modules.billing.service import require_feature, require_quota
from app.modules.consent import service as consent
from app.modules.translation import service
from app.modules.translation.models import TranslationSession
from app.modules.translation.schemas import (
    ConsentNotice,
    ConsentRequest,
    CorrectionRequest,
    LanguageCoverage,
    SessionCreate,
    SessionOut,
    SessionUpdate,
    TextTurnRequest,
    TranscriptOut,
    TranslationOut,
    TurnOut,
    WsTicket,
)

router = APIRouter(prefix="/translation", tags=["translation"])
Translator = Annotated[CurrentUser, Depends(require("translation:use"))]

WS_TICKET_TTL = 60
MAX_UPLOAD_BYTES = 4 * 1024 * 1024
_ENCODINGS = {
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/wave": "wav",
    "audio/webm": "webm_opus",
    "audio/ogg": "ogg_opus",
    "audio/mpeg": "mp3",
    "audio/l16": "pcm16",
    "application/octet-stream": "pcm16",
}


async def _session_out(session: TenantSession, ts: TranslationSession) -> SessionOut:
    out = SessionOut.model_validate(ts)
    out.consent_missing = await service.missing_consent(session, ts)
    return out


@router.get("/languages", response_model=list[LanguageCoverage])
async def languages(_: Translator) -> list[LanguageCoverage]:
    routing = get_routing()
    out = []
    for code in get_settings().languages:
        names = LANGUAGE_NAMES.get(code, (code, code))
        providers = {cap: routing.routes[cap].chain(code)[0] for cap in (Capability.ASR, Capability.TTS)}
        mt = routing.routes[Capability.MT].default
        voice = has_voice(code)
        used = [(Capability.ASR, providers[Capability.ASR]), (Capability.MT, mt)]
        if voice:
            used.append((Capability.TTS, providers[Capability.TTS]))
        is_mock = any(get_provider(c, n).is_mock for c, n in used)
        out.append(
            LanguageCoverage(
                code=code,
                name=names[0],
                native_name=names[1],
                asr=providers[Capability.ASR],
                mt=mt,
                tts=providers[Capability.TTS] if voice else None,
                voice=voice,
                rtl=code in RTL_LANGUAGES,
                is_mock=is_mock,
            )
        )
    return out


@router.get("/consent-notice", response_model=list[ConsentNotice])
async def consent_notices(_: Translator) -> list[ConsentNotice]:
    return [
        ConsentNotice(
            language=lang,
            version=consent.CONSENT_TEXT_VERSION,
            text=str(n["text"]),
            reviewed=bool(n["reviewed"]),
        )
        for lang, n in consent.CONSENT_NOTICES.items()
    ]


@router.post(
    "/sessions",
    response_model=SessionOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_feature("translator"))],
)
async def create_session(
    data: SessionCreate, request: Request, user: Translator, session: TenantSession
) -> SessionOut:
    ts = await service.create_session(session, user.org_id, user.id, data)
    await audit(
        session,
        request=request,
        action="translation.session.create",
        organization_id=user.org_id,
        actor_user_id=user.id,
        resource_type="translation_session",
        resource_id=ts.id,
        patient_id=data.patient_id,
    )
    return await _session_out(session, ts)


@router.get("/sessions", response_model=list[SessionOut])
async def list_sessions(
    user: Translator,
    session: TenantSession,
    request: Request,
    limit: int = 50,
    patient_id: uuid.UUID | None = None,
) -> list[SessionOut]:
    """Your own recent conversations; with ``patient_id``, every conversation in this patient's record (any
    clinician of the organization, consultations excluded: they have their own list)."""
    stmt = service.SessionRepository(session, user.org_id).query()
    if patient_id is None:
        stmt = stmt.where(TranslationSession.created_by == user.id)
    else:
        stmt = stmt.where(
            TranslationSession.patient_id == patient_id, TranslationSession.consultation_id.is_(None)
        )
    rows = (
        (
            await session.execute(
                stmt.order_by(TranslationSession.started_at.desc()).limit(min(max(limit, 1), 100))
            )
        )
        .scalars()
        .all()
    )
    if patient_id is not None:
        await audit(
            session,
            request=request,
            action="patient.conversations.read",
            organization_id=user.org_id,
            actor_user_id=user.id,
            resource_type="patient",
            resource_id=patient_id,
            patient_id=patient_id,
            metadata={"count": len(rows)},
        )
    return [SessionOut.model_validate(r) for r in rows]


@router.get("/sessions/{session_id}", response_model=SessionOut)
async def get_session(session_id: uuid.UUID, user: Translator, session: TenantSession) -> SessionOut:
    return await _session_out(session, await service.get_session(session, user.org_id, session_id))


@router.patch("/sessions/{session_id}", response_model=SessionOut)
async def update_session(
    session_id: uuid.UUID, data: SessionUpdate, user: Translator, session: TenantSession
) -> SessionOut:
    ts = await service.get_session(session, user.org_id, session_id, for_update=True)
    if data.doctor_language:
        ts.doctor_language = data.doctor_language
    if data.auto_detect is True:
        ts.auto_detect, ts.patient_language = True, None
    elif data.patient_language:
        ts.patient_language, ts.auto_detect = data.patient_language, False
    return await _session_out(session, ts)


async def _transition(
    session_id: uuid.UUID,
    user: CurrentUser,
    session: TenantSession,
    request: Request,
    new_status: Literal["active", "paused", "ended"],
) -> SessionOut:
    ts = await service.get_session(session, user.org_id, session_id, for_update=True)
    await service.set_status(session, ts, new_status)
    await audit(
        session,
        request=request,
        action=f"translation.session.{new_status}",
        organization_id=user.org_id,
        actor_user_id=user.id,
        resource_type="translation_session",
        resource_id=ts.id,
    )
    return await _session_out(session, ts)


@router.post("/sessions/{session_id}/pause", response_model=SessionOut)
async def pause(
    session_id: uuid.UUID, request: Request, user: Translator, session: TenantSession
) -> SessionOut:
    return await _transition(session_id, user, session, request, "paused")


@router.post("/sessions/{session_id}/resume", response_model=SessionOut)
async def resume(
    session_id: uuid.UUID, request: Request, user: Translator, session: TenantSession
) -> SessionOut:
    return await _transition(session_id, user, session, request, "active")


@router.post("/sessions/{session_id}/end", response_model=SessionOut)
async def end(
    session_id: uuid.UUID, request: Request, user: Translator, session: TenantSession
) -> SessionOut:
    return await _transition(session_id, user, session, request, "ended")


@router.post("/sessions/{session_id}/consent", response_model=SessionOut)
async def record_consent(
    session_id: uuid.UUID, data: ConsentRequest, request: Request, user: Translator, session: TenantSession
) -> SessionOut:
    ts = await service.get_session(session, user.org_id, session_id)
    rows = await consent.record(
        session,
        organization_id=user.org_id,
        captured_by=user.id,
        purposes=service.AUDIO_CONSENT,
        granted=data.granted,
        method=data.method,
        language_presented=data.language_presented,
        translation_session_id=ts.id,
        patient_id=ts.patient_id,
        witness_name=data.witness_name,
    )
    await audit(
        session,
        request=request,
        action="consent.record",
        organization_id=user.org_id,
        actor_user_id=user.id,
        resource_type="translation_session",
        resource_id=ts.id,
        patient_id=ts.patient_id,
        metadata={"purposes": [r.purpose for r in rows], "granted": data.granted, "method": data.method},
    )
    return await _session_out(session, ts)


@router.post(
    "/sessions/{session_id}/ws-ticket",
    response_model=WsTicket,
    dependencies=[Depends(require_quota("ai_audio_minutes"))],
)
async def ws_ticket(session_id: uuid.UUID, user: Translator, session: TenantSession) -> WsTicket:
    ts = await service.get_session(session, user.org_id, session_id)
    ticket = secrets.token_urlsafe(32)
    await get_redis().set(
        f"wsticket:{ticket}",
        json.dumps({"user_id": str(user.id), "org_id": str(user.org_id), "session_id": str(ts.id)}),
        ex=WS_TICKET_TTL,
    )
    return WsTicket(
        ticket=ticket, expires_in=WS_TICKET_TTL, url=f"/api/v1/ws/translation/{ts.id}?ticket={ticket}"
    )


@router.post("/sessions/{session_id}/text", response_model=TurnOut)
async def text_turn(
    session_id: uuid.UUID, data: TextTurnRequest, request: Request, user: Translator, session: TenantSession
) -> TurnOut:
    ts = await service.get_session(session, user.org_id, session_id)
    out = await service.process_turn(
        session,
        ts,
        user.id,
        service.TurnInput(speaker_role=data.speaker_role, text=data.text, language=data.language),
    )
    await audit(
        session,
        request=request,
        action="translation.turn",
        organization_id=user.org_id,
        actor_user_id=user.id,
        resource_type="translation_session",
        resource_id=ts.id,
        patient_id=ts.patient_id,
        metadata={"mode": "text", "speaker": out.transcript.speaker_role},
    )
    return out


@router.post(
    "/sessions/{session_id}/process",
    response_model=TurnOut,
    dependencies=[Depends(require_quota("ai_audio_minutes"))],
)
async def audio_turn(
    session_id: uuid.UUID,
    request: Request,
    user: Translator,
    session: TenantSession,
    file: Annotated[
        UploadFile, File(description="One utterance: WAV, WebM/Ogg Opus, MP3 or raw PCM16 16 kHz")
    ],
    speaker_role: Annotated[Literal["doctor", "patient"], Form()],
    language: Annotated[Language | None, Form()] = None,
) -> TurnOut:
    """Non-streaming fallback for poor networks: upload one utterance."""
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise AppError("Audio is too large. Upload one utterance of up to 60 seconds.")
    encoding = _ENCODINGS.get((file.content_type or "").split(";")[0].lower())
    if encoding is None:
        raise AppError("Unsupported audio type. Use WAV, WebM/Ogg Opus, MP3 or raw 16 kHz PCM16.")
    ts = await service.get_session(session, user.org_id, session_id)
    out = await service.process_turn(
        session,
        ts,
        user.id,
        service.TurnInput(
            speaker_role=speaker_role,
            audio=AudioInput(data=data, encoding=encoding),
            language=language,
        ),
    )
    await audit(
        session,
        request=request,
        action="translation.turn",
        organization_id=user.org_id,
        actor_user_id=user.id,
        resource_type="translation_session",
        resource_id=ts.id,
        patient_id=ts.patient_id,
        metadata={"mode": "voice_upload", "speaker": speaker_role},
    )
    return out


@router.get("/sessions/{session_id}/transcript", response_model=list[TurnOut])
async def transcript(
    session_id: uuid.UUID, request: Request, user: Translator, session: TenantSession
) -> list[TurnOut]:
    ts = await service.get_session(session, user.org_id, session_id)
    await audit(
        session,
        request=request,
        action="translation.transcript.read",
        organization_id=user.org_id,
        actor_user_id=user.id,
        resource_type="translation_session",
        resource_id=ts.id,
        patient_id=ts.patient_id,
    )
    return await service.list_turns(session, ts)


@router.patch("/transcripts/{transcript_id}", response_model=TranscriptOut)
async def correct_transcript(
    transcript_id: uuid.UUID,
    data: CorrectionRequest,
    request: Request,
    user: Translator,
    session: TenantSession,
) -> TranscriptOut:
    t = await service.correct_transcript(session, user.org_id, user.id, transcript_id, data.corrected_text)
    await audit(
        session,
        request=request,
        action="translation.transcript.correct",
        organization_id=user.org_id,
        actor_user_id=user.id,
        resource_type="transcript",
        resource_id=t.id,
    )
    return service.transcript_out(t)


@router.patch("/translations/{translation_id}", response_model=TranslationOut)
async def correct_translation(
    translation_id: uuid.UUID,
    data: CorrectionRequest,
    request: Request,
    user: Translator,
    session: TenantSession,
) -> TranslationOut:
    tr = await service.correct_translation(session, user.org_id, user.id, translation_id, data.corrected_text)
    await audit(
        session,
        request=request,
        action="translation.correct",
        organization_id=user.org_id,
        actor_user_id=user.id,
        resource_type="translation",
        resource_id=tr.id,
    )
    return service.translation_out(tr)


@router.get(
    "/translations/{translation_id}/audio",
    response_class=Response,
    responses={200: {"content": {"audio/mpeg": {}, "audio/wav": {}}}},
)
async def translation_audio(translation_id: uuid.UUID, user: Translator, session: TenantSession) -> Response:
    audio, mime = await service.get_audio(session, user.org_id, user.id, translation_id)
    return Response(content=audio, media_type=mime, headers={"Cache-Control": "no-store"})
