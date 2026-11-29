"""Two-way translation pipeline (ARCHITECTURE.md § 5.1).

One turn = speech (or typed text) from the doctor or the patient:
  ASR (with language auto-detect when needed) -> MT -> medical-term checks -> back-translation
  confidence -> persist (originals immutable) -> TTS for the listener (cached 24 h, encrypted).

Translation works without a registered patient and without any EHR (standalone mode). This module
must not import the patients or integrations modules.
"""

from __future__ import annotations

import asyncio
import functools
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal

import structlog
from redis.exceptions import RedisError
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai import service as ai
from app.ai.interfaces import (
    ASRHints,
    ASRPartial,
    ASRResult,
    AudioInput,
    Capability,
    ProviderError,
    ProviderMeta,
    VoiceSpec,
)
from app.ai.interfaces.text import Glossary, GlossaryEntry
from app.ai.safety.protect import translate_protecting_drugs
from app.ai.safety.quality import assess
from app.ai.safety.terms import check_translation, medicine_sound_alikes
from app.ai.service import AICallContext
from app.core.config import get_settings
from app.core.crypto import decrypt_bytes, encrypt_bytes
from app.core.db import get_sessionmaker, set_tenant, utcnow
from app.core.errors import AppError, Conflict, NotFound, ProviderUnavailable
from app.core.languages import has_voice, language_name
from app.core.redis import get_redis
from app.core.tenancy import TenantRepository
from app.modules.consent import service as consent
from app.modules.consent.service import ConsentRequired
from app.modules.translation import segmenting
from app.modules.translation.keyterms import keyterms_for
from app.modules.translation.models import (
    AudioSession,
    Transcript,
    Translation,
    TranslationGlossary,
    TranslationSession,
)
from app.modules.translation.schemas import (
    MedicineCheck,
    ProtectedTerm,
    SessionCreate,
    TranscriptOut,
    TranslationOut,
    TurnOut,
    Warning,
)

log = structlog.get_logger(__name__)

TTS_TTL_SECONDS = 24 * 3600
MAX_TURN_AUDIO_MS = 60_000
AUDIO_CONSENT: list[consent.Purpose] = ["audio_recording", "ai_processing"]
TEXT_CONSENT: list[consent.Purpose] = ["ai_processing"]

# Medical vocabulary hints for ASR (vendors that support key-term boosting use the first 50).


class SessionRepository(TenantRepository[TranslationSession]):
    model = TranslationSession


# --- sessions --------------------------------------------------------------------------------------


async def create_session(
    session: AsyncSession, org_id: uuid.UUID, user_id: uuid.UUID, data: SessionCreate
) -> TranslationSession:
    if data.patient_id is not None:
        found = (
            await session.execute(
                text("SELECT 1 FROM patients WHERE id = :id AND deleted_at IS NULL"), {"id": data.patient_id}
            )
        ).first()  # RLS keeps this inside the tenant
        if not found:
            raise NotFound("Patient not found")
    row = TranslationSession(
        organization_id=org_id,
        created_by=user_id,
        patient_id=data.patient_id,
        title=data.title,
        doctor_language=data.doctor_language,
        patient_language=data.patient_language,
        auto_detect=data.auto_detect,
        status="active",
        started_at=utcnow(),
    )
    session.add(row)
    await session.flush()
    await session.refresh(row)
    return row


async def get_session(
    session: AsyncSession, org_id: uuid.UUID, session_id: uuid.UUID, *, for_update: bool = False
) -> TranslationSession:
    row = await SessionRepository(session, org_id).get(session_id, for_update=for_update)
    if row is None:
        raise NotFound("Translation session not found")
    return row


async def missing_consent(session: AsyncSession, ts: TranslationSession) -> list[str]:
    return await consent.missing_purposes(
        session,
        organization_id=ts.organization_id,
        purposes=AUDIO_CONSENT,
        translation_session_id=ts.id,
        consultation_id=ts.consultation_id,
    )


async def set_status(
    session: AsyncSession, ts: TranslationSession, status: Literal["active", "paused", "ended"]
) -> None:
    if ts.status == "ended":
        raise Conflict("This session has ended.")
    ts.status = status
    if status == "ended":
        ts.ended_at = utcnow()


# --- the pipeline ----------------------------------------------------------------------------------

HANDS_FREE_MIN_LANGUAGE_CONFIDENCE = 0.6


def hands_free_check(ts: TranslationSession) -> None:
    """Hands-free mode tells speakers apart by language: the patient's must be auto-detected or differ from
    the doctor's."""
    if ts.mode == "transcribe" or not (
        ts.auto_detect or (ts.patient_language and ts.patient_language != ts.doctor_language)
    ):
        raise AppError(
            "Hands-free mode needs the patient's language set to Auto-detect, or to a language different "
            "from the doctor's. Use the Doctor speaking / Patient speaking buttons."
        )


def _attribute_speaker(
    ts: TranslationSession, language: str, confidence: float | None
) -> Literal["doctor", "patient"]:
    """Doctor's language -> doctor; the patient's language (with auto-detect: any other language) -> patient.
    An unclear language is refused, never guessed."""
    if confidence is not None and confidence < HANDS_FREE_MIN_LANGUAGE_CONFIDENCE:
        raise AppError(
            "The language was unclear, so the speaker is unknown. Use the speaker buttons for this turn."
        )
    if language == ts.doctor_language:
        return "doctor"
    if language == ts.patient_language or ts.auto_detect:
        return "patient"
    raise AppError(
        f"Speech in {language_name(language)} matches neither the doctor's nor the patient's language. "
        "Use the speaker buttons for this turn."
    )


@dataclass
class StreamedTranscript:
    """Text recognised by streaming speech recognition while the person spoke (live captions)."""

    text: str
    language: str | None
    language_confidence: float | None
    meta: ProviderMeta


@dataclass
class TurnInput:
    # "auto" (hands-free): the speaker is inferred from the detected language; see _attribute_speaker
    speaker_role: Literal["doctor", "patient", "auto"]
    audio: AudioInput | None = None
    text: str | None = None
    language: str | None = None  # explicit override for this turn
    mock_transcript: str | None = None  # dev/test only, honoured by mock ASR
    # Voice turn already transcribed by the live stream: the audio is kept for its length, not re-recognised
    streamed: StreamedTranscript | None = None


@dataclass
class _Timer:
    marks: dict[str, int] = field(default_factory=dict)

    async def run(self, name: str, coro):  # type: ignore[no-untyped-def]
        started = time.perf_counter()
        try:
            return await coro
        finally:
            self.marks[name] = int((time.perf_counter() - started) * 1000)


async def _last_patient_language(session: AsyncSession, ts: TranslationSession) -> str | None:
    return (
        await session.execute(
            select(Transcript.language)
            .where(Transcript.translation_session_id == ts.id, Transcript.speaker_role == "patient")
            .order_by(Transcript.sequence.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


def _ctx(
    session: AsyncSession, ts: TranslationSession, user_id: uuid.UUID, task: str, language: str | None
) -> AICallContext:
    return AICallContext(
        organization_id=ts.organization_id,
        user_id=user_id,
        session=session,
        task=task,
        language=language,
        resource_type="translation_session",
        resource_id=ts.id,
    )


def _provider_error(exc: ProviderError, what: str) -> AppError:
    log.warning("translation_provider_failure", stage=what, kind=exc.kind, provider=exc.provider)
    if exc.kind in ("transient", "rate_limited", "auth"):
        return ProviderUnavailable(f"The {what} service is temporarily unavailable. Please try again.")
    if what == "language detection":
        return AppError("The language could not be detected. Select the patient's language manually.")
    return AppError(f"The {what} service could not process this input.")


# Reports a result as soon as it exists: ("transcript", {...}), ("translation", {...}),
# ("translation_update", {...}). The live gateway sends each to the browser at once.
Emit = Callable[[str, dict[str, Any]], Awaitable[None]]


async def process_turn(
    session: AsyncSession,
    ts: TranslationSession,
    user_id: uuid.UUID,
    turn: TurnInput,
    emit: Emit | None = None,
) -> TurnOut:
    if ts.status != "active":
        raise Conflict("The session is paused or has ended. Resume it to continue.")
    missing = await consent.missing_purposes(
        session,
        organization_id=ts.organization_id,
        purposes=AUDIO_CONSENT if turn.audio is not None else TEXT_CONSENT,
        translation_session_id=ts.id,
        consultation_id=ts.consultation_id,
    )
    if missing:
        raise ConsentRequired("Record the patient's consent before translating.", extra={"missing": missing})
    if turn.audio is not None and turn.audio.duration_ms > MAX_TURN_AUDIO_MS:
        raise AppError("This turn is longer than 60 seconds. Pause between sentences and try again.")

    timer = _Timer()
    auto = turn.speaker_role == "auto"
    if auto:
        hands_free_check(ts)
    patient_side = turn.speaker_role == "patient"
    detect = auto or (patient_side and ts.auto_detect and turn.language is None)
    source: str | None = (
        None
        if auto
        else turn.language
        or (None if detect else (ts.patient_language if patient_side else ts.doctor_language))
    )

    # 1. Speech -> text (or typed text), with language detection where needed
    language_confidence: float | None = None
    asr_meta = None
    if turn.streamed is not None:
        source_text, asr_meta, asr_confidence = turn.streamed.text.strip(), turn.streamed.meta, None
        source = source or turn.streamed.language
        language_confidence = turn.streamed.language_confidence
    elif turn.audio is not None:
        keyterms = await keyterms_for(session, ts)
        try:
            asr = await timer.run(
                "asr",
                ai.call(
                    Capability.ASR,
                    lambda p: p.transcribe(
                        turn.audio,
                        source,
                        ASRHints(phrases=keyterms, mock_transcript=turn.mock_transcript),
                    ),
                    ctx=_ctx(session, ts, user_id, "translation_asr", source),
                    key=source,
                ),
            )
        except ProviderError as exc:
            raise _provider_error(exc, "speech recognition") from exc
        source_text, asr_meta = asr.text.strip(), asr.meta
        source = source or asr.language
        language_confidence = asr.language_confidence
        asr_confidence = asr.confidence
    else:
        source_text, asr_confidence = (turn.text or "").strip(), None
    if source is None and source_text:  # typed text, or a live stream that reported no language
        try:
            lid = await timer.run(
                "langid",
                ai.call(
                    Capability.LANGID,
                    lambda p: p.detect_text(source_text, get_settings().languages),
                    ctx=_ctx(session, ts, user_id, "translation_langid", None),
                ),
            )
        except ProviderError as exc:
            raise _provider_error(exc, "language detection") from exc
        source, language_confidence = lid.language, lid.confidence
    if not source_text:
        raise AppError("No speech was recognised. Please speak again, closer to the microphone.")
    if source not in get_settings().languages:
        raise AppError(
            f"The detected language ({source}) is not enabled. Select the patient's language manually."
        )
    speaker: Literal["doctor", "patient"] = "patient" if patient_side else "doctor"
    if auto:
        speaker = _attribute_speaker(ts, source, language_confidence)
        patient_side = speaker == "patient"

    # 2. Target language (scribe-only capture keeps the speaker's language)
    target: str | None
    if ts.mode == "transcribe":
        target = source
    elif patient_side:
        target = ts.doctor_language
    else:
        target = ts.patient_language or await _last_patient_language(session, ts)
        if target is None:
            raise AppError(
                "The patient's language is not known yet. Let the patient speak first, or select it."
            )
    assert source is not None

    # 3. Persist the transcript (original text is immutable)
    locked = await get_session(session, ts.organization_id, ts.id, for_update=True)
    locked.turn_count += 1
    audio_row = None
    if turn.audio is not None:
        audio_row = AudioSession(
            organization_id=ts.organization_id,
            translation_session_id=ts.id,
            purpose="translation",
            codec=turn.audio.encoding,
            sample_rate_hz=turn.audio.sample_rate_hz,
            duration_ms=turn.audio.duration_ms,
            size_bytes=len(turn.audio.data),
            retained=False,
        )
        session.add(audio_row)
        await session.flush()
    transcript = Transcript(
        organization_id=ts.organization_id,
        translation_session_id=ts.id,
        audio_session_id=audio_row.id if audio_row else None,
        sequence=locked.turn_count,
        speaker_role=speaker,
        speaker_attribution="language" if auto else "selected",
        input_mode="voice" if turn.audio is not None else "text",
        language=source,
        language_confidence=language_confidence,
        text=source_text,
        end_ms=turn.audio.duration_ms if turn.audio else None,
        asr_confidence=asr_confidence,
        provider=asr_meta.provider if asr_meta else None,
        model=asr_meta.model if asr_meta else None,
        is_mock=bool(asr_meta and asr_meta.is_mock),
        created_by=user_id,
    )
    session.add(transcript)
    await session.flush()
    if emit is not None:  # what was said, before any translation work
        await emit("transcript", {"transcript": transcript_out(transcript).model_dump(mode="json")})

    if ts.mode == "transcribe":  # scribe-only capture: no translation, no speech output
        return TurnOut(transcript=transcript_out(transcript), translation=None, latency_ms=timer.marks)

    # 4. Translate. The checks in code (numbers, medicine names) run at once; the back-translation estimate of
    #    meaning and the voice then run side by side, so neither waits for the other and the text waits for
    #    neither.
    translation_row: Translation | None = None
    audio_url: str | None = None
    tts_error: str | None = None
    reverse_glossary: Glossary | None = None
    if source == target:
        translated_text, mt_meta = source_text, None
    else:
        forward_glossary = await approved_glossary(session, ts.organization_id, source, target)
        reverse_glossary = await approved_glossary(session, ts.organization_id, target, source)
        try:
            mt = await timer.run(
                "mt",
                ai.call(
                    Capability.MT,
                    lambda p: translate_protecting_drugs(p, source_text, source, target, forward_glossary),
                    ctx=_ctx(session, ts, user_id, "translation_mt", f"{source}-{target}"),
                    key=f"{source}-{target}",
                ),
            )
        except ProviderError as exc:
            raise _provider_error(exc, "translation") from exc
        translated_text, mt_meta = mt.text.strip(), mt.meta
    terms = check_translation(source_text, translated_text)
    want_back = source != target and get_settings().translation_back_translation
    first = assess(
        source=source_text,
        back_translation=source_text if source == target else None,
        term_warnings=terms.warnings,
        language_confidence=language_confidence,
    )
    translation_row = Translation(
        organization_id=ts.organization_id,
        transcript_id=transcript.id,
        source_language=source,
        target_language=target,
        translated_text=translated_text,
        back_translation=None,
        confidence=first.score,
        confidence_band=first.band,
        warnings=[w.as_dict() for w in first.warnings],
        protected_terms=[{"kind": t.kind, "text": t.text} for t in terms.protected_terms],
        provider=mt_meta.provider if mt_meta else None,
        model=mt_meta.model if mt_meta else None,
        is_mock=bool(mt_meta and mt_meta.is_mock),
    )
    session.add(translation_row)
    await session.flush()
    if emit is not None:
        await emit(
            "translation",
            {
                "translation": translation_out(translation_row).model_dump(mode="json"),
                "checking": want_back,  # the meaning check is still running
                "latency_ms": dict(timer.marks),
            },
        )
    row = translation_row

    async def check_meaning() -> None:
        """Back-translation on its own session (the voice is being made on the main one meanwhile)."""
        back: str | None = None
        async with get_sessionmaker()() as side:
            await set_tenant(side, ts.organization_id)
            try:
                bt = await timer.run(
                    "back_translation",
                    ai.call(
                        Capability.MT,
                        lambda p: translate_protecting_drugs(
                            p, translated_text, target, source, reverse_glossary
                        ),
                        ctx=_ctx(side, ts, user_id, "translation_back", f"{target}-{source}"),
                        key=f"{target}-{source}",
                    ),
                )
                back = bt.text.strip()
                await side.commit()  # its usage record
            except ProviderError:
                back = None  # confidence stays "medium at most"
        final = assess(
            source=source_text,
            back_translation=back,
            term_warnings=terms.warnings,
            language_confidence=language_confidence,
        )
        row.back_translation = back
        row.confidence = final.score
        row.confidence_band = final.band
        row.warnings = [w.as_dict() for w in final.warnings]
        if emit is not None:
            await emit("translation_update", {"translation": translation_out(row).model_dump(mode="json")})

    # 5. Speech for the listener (failure here never loses the text). Text-only languages have no voice.
    text_only = not has_voice(target)

    async def speak() -> None:
        nonlocal audio_url, tts_error
        if text_only:
            return
        try:
            await timer.run("tts", synthesize_and_cache(session, ts, user_id, row))
            audio_url = audio_url_for(row.id)
        except (ProviderError, RedisError) as exc:
            tts_error = "Spoken translation is unavailable right now; the text translation is shown."
            log.warning("tts_failed", error_type=type(exc).__name__)

    if want_back:
        await asyncio.gather(check_meaning(), speak())
    else:
        await speak()
    await session.flush()

    return TurnOut(
        transcript=transcript_out(transcript),
        translation=translation_out(translation_row),
        audio_url=audio_url,
        tts_error=tts_error,
        text_only=text_only,
        latency_ms=timer.marks,
    )


# --- speech output cache ------------------------------------------------------------------------------


def audio_url_for(translation_id: uuid.UUID) -> str:
    return f"/api/v1/translation/translations/{translation_id}/audio"


def _tts_key(org_id: uuid.UUID, translation_id: uuid.UUID) -> str:
    return f"tts:{org_id}:{translation_id}"


async def approved_glossary(
    session: AsyncSession, org_id: uuid.UUID, source: str, target: str
) -> Glossary | None:
    """The organization's approved terms for one language direction (proposed terms are never applied)."""
    rows = (
        await session.execute(
            select(TranslationGlossary.term, TranslationGlossary.preferred_translation).where(
                TranslationGlossary.organization_id == org_id,
                TranslationGlossary.source_language == source,
                TranslationGlossary.target_language == target,
                TranslationGlossary.status == "approved",
            )
        )
    ).all()
    return Glossary(entries=[GlossaryEntry(term=t, translation=tr) for t, tr in rows]) if rows else None


async def synthesize_and_cache(
    session: AsyncSession, ts: TranslationSession, user_id: uuid.UUID, translation: Translation
) -> tuple[bytes, str]:
    tts = await ai.call(
        Capability.TTS,
        lambda p: p.synthesize(translation.effective_text, translation.target_language, VoiceSpec(), "mp3"),
        ctx=_ctx(session, ts, user_id, "translation_tts", translation.target_language),
        key=translation.target_language,
    )
    mime = "audio/wav" if tts.encoding == "wav" else "audio/mpeg"
    blob = mime.encode() + b"\n" + encrypt_bytes(tts.audio, associated_data=str(translation.id).encode())
    await get_redis().set(_tts_key(ts.organization_id, translation.id), blob.hex(), ex=TTS_TTL_SECONDS)
    return tts.audio, mime


async def get_audio(
    session: AsyncSession, org_id: uuid.UUID, user_id: uuid.UUID, translation_id: uuid.UUID
) -> tuple[bytes, str]:
    translation, _ = await get_translation(session, org_id, translation_id)
    cached = await get_redis().get(_tts_key(org_id, translation_id))
    if cached:
        raw = bytes.fromhex(cached)
        mime, _, blob = raw.partition(b"\n")
        return decrypt_bytes(blob, associated_data=str(translation_id).encode()), mime.decode()
    ts_id = (
        await session.execute(
            select(Transcript.translation_session_id).where(Transcript.id == translation.transcript_id)
        )
    ).scalar_one()
    ts = await get_session(session, org_id, ts_id)  # type: ignore[arg-type]
    if not has_voice(translation.target_language):
        raise NotFound(f"Spoken playback is not available in {language_name(translation.target_language)}.")
    try:
        return await synthesize_and_cache(session, ts, user_id, translation)
    except ProviderError as exc:
        raise _provider_error(exc, "speech") from exc


# --- reads & corrections ------------------------------------------------------------------------------


async def get_translation(
    session: AsyncSession, org_id: uuid.UUID, translation_id: uuid.UUID
) -> tuple[Translation, Transcript]:
    row = (
        await session.execute(
            select(Translation, Transcript)
            .join(Transcript, Transcript.id == Translation.transcript_id)
            .where(Translation.organization_id == org_id, Translation.id == translation_id)
        )
    ).first()
    if row is None:
        raise NotFound("Translation not found")
    return row[0], row[1]


async def get_transcript_row(
    session: AsyncSession, org_id: uuid.UUID, transcript_id: uuid.UUID
) -> Transcript:
    row = (
        await session.execute(
            select(Transcript).where(Transcript.organization_id == org_id, Transcript.id == transcript_id)
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("Transcript not found")
    return row


async def list_turns(session: AsyncSession, ts: TranslationSession) -> list[TurnOut]:
    rows = (
        await session.execute(
            select(Transcript, Translation)
            .outerjoin(Translation, Translation.transcript_id == Transcript.id)
            .where(
                Transcript.organization_id == ts.organization_id, Transcript.translation_session_id == ts.id
            )
            .order_by(Transcript.sequence)
        )
    ).all()
    return [
        TurnOut(
            transcript=transcript_out(t),
            translation=translation_out(tr) if tr else None,
            audio_url=audio_url_for(tr.id) if tr else None,
        )
        for t, tr in rows
    ]


def transcript_out(t: Transcript) -> TranscriptOut:
    return TranscriptOut(
        id=t.id,
        sequence=t.sequence,
        speaker_role=t.speaker_role,
        speaker_attribution=t.speaker_attribution,
        input_mode=t.input_mode,
        language=t.language,
        language_confidence=t.language_confidence,
        text=t.text,
        corrected_text=t.corrected_text,
        asr_confidence=t.asr_confidence,
        duration_ms=t.end_ms,
        provider=t.provider,
        is_mock=t.is_mock,
        created_at=t.created_at,
        medicine_checks=[
            MedicineCheck(heard=heard, known=known)
            for heard, known in medicine_sound_alikes(t.corrected_text or t.text)
        ],
        clean_text=t.clean_text,
    )


def translation_out(tr: Translation) -> TranslationOut:
    return TranslationOut(
        id=tr.id,
        source_language=tr.source_language,
        target_language=tr.target_language,
        translated_text=tr.translated_text,
        corrected_text=tr.corrected_text,
        back_translation=tr.back_translation,
        confidence=tr.confidence,
        confidence_band=tr.confidence_band,
        warnings=[Warning.model_validate(w) for w in tr.warnings],
        protected_terms=[ProtectedTerm.model_validate(p) for p in tr.protected_terms],
        provider=tr.provider,
        is_mock=tr.is_mock,
    )


async def correct_translation(
    session: AsyncSession,
    org_id: uuid.UUID,
    user_id: uuid.UUID,
    translation_id: uuid.UUID,
    corrected: str | None,
) -> Translation:
    translation, _ = await get_translation(session, org_id, translation_id)
    translation.corrected_text = corrected
    translation.corrected_by = user_id if corrected else None
    translation.corrected_at = utcnow() if corrected else None
    # Spoken output must match what the doctor approved: drop the cached audio.
    try:
        await get_redis().delete(_tts_key(org_id, translation_id))
    except RedisError:
        log.warning("tts_cache_invalidate_failed")
    return translation


async def correct_transcript(
    session: AsyncSession,
    org_id: uuid.UUID,
    user_id: uuid.UUID,
    transcript_id: uuid.UUID,
    corrected: str | None,
) -> Transcript:
    transcript = await get_transcript_row(session, org_id, transcript_id)
    transcript.corrected_text = corrected
    transcript.corrected_by = user_id if corrected else None
    transcript.corrected_at = utcnow() if corrected else None
    return transcript


async def live_captions(
    session: AsyncSession,
    ts: TranslationSession,
    user_id: uuid.UUID,
    frames: AsyncIterator[bytes],
    *,
    language: str | None,
    mock_transcript: str | None = None,
) -> AsyncIterator[ASRPartial]:
    """Streaming speech recognition for one turn: partial text while the person speaks, then the final.

    Raises ProviderError when the provider cannot stream; the caller then processes the same audio as a normal
    turn, so nothing the person said is lost.
    """
    ctx = _ctx(session, ts, user_id, "translation_asr_stream", language)
    hints = ASRHints(phrases=await keyterms_for(session, ts), mock_transcript=mock_transcript)
    async for event in ai.stream(
        Capability.ASR,
        lambda p: p.stream(frames, language, hints),
        ctx=ctx,
        key=language,
    ):
        yield event


async def live_captions_available(session: AsyncSession, ts: TranslationSession, user_id: uuid.UUID) -> bool:
    try:
        return await ai.can_stream(
            Capability.ASR, ctx=_ctx(session, ts, user_id, "translation_asr_stream", None)
        )
    except (KeyError, ProviderError):
        return False


async def _transcribe_auto(clip: AudioInput, hints: ASRHints, provider: Any) -> ASRResult:
    result: ASRResult = await provider.transcribe(clip, None, hints)
    return result


async def recognise_by_language(
    session: AsyncSession,
    ts: TranslationSession,
    user_id: uuid.UUID,
    audio: AudioInput,
    *,
    mock_transcript: str | None = None,
) -> list[tuple[AudioInput, StreamedTranscript]]:
    """A hands-free turn split where the language (so the speaker) changes.

    Cut at pauses, each piece recognised on its own with language detection, same-language neighbours joined
    (segmenting.py). One entry per speaker contribution, each with its own audio, in order."""
    spans = segmenting.speech_spans(audio.data, audio.sample_rate_hz)
    hints = ASRHints(
        phrases=await keyterms_for(session, ts), mock_transcript=mock_transcript if len(spans) == 1 else None
    )

    async def recognise(span: segmenting.Span) -> ASRResult:
        """One piece, on its own session (pieces run at the same time; each logs its own usage)."""
        clip = AudioInput(
            data=audio.data[span.start : span.end], encoding="pcm16", sample_rate_hz=audio.sample_rate_hz
        )
        async with get_sessionmaker()() as side:
            await set_tenant(side, ts.organization_id)
            result = await ai.call(
                Capability.ASR,
                functools.partial(_transcribe_auto, clip, hints),
                ctx=_ctx(side, ts, user_id, "translation_asr", None),
            )
            await side.commit()
            return result

    try:
        results = await asyncio.gather(*(recognise(span) for span in spans))
    except ProviderError as exc:
        raise _provider_error(exc, "speech recognition") from exc
    pieces = [
        segmenting.Piece(span, asr.text, asr.language, asr.language_confidence)
        for span, asr in zip(spans, results, strict=True)
    ]
    meta: ProviderMeta | None = results[-1].meta if results else None
    if meta is None:
        return []
    return [
        (
            AudioInput(
                data=audio.data[p.span.start : p.span.end],
                encoding="pcm16",
                sample_rate_hz=audio.sample_rate_hz,
            ),
            StreamedTranscript(
                text=p.text, language=p.language, language_confidence=p.language_confidence, meta=meta
            ),
        )
        for p in segmenting.join_same_language(pieces)
    ]
