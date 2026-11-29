"""AI Medical Scribe (Phase 3): consultation transcript -> structured, source-linked draft note -> doctor
review -> approval -> PDF. AI never approves; every save is a versioned snapshot."""

from __future__ import annotations

import uuid
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai import service as ai
from app.ai.interfaces import Capability, LLMInputs, ProviderError
from app.ai.service import AICallContext
from app.core.db import get_sessionmaker, set_tenant, utcnow
from app.core.errors import AppError, Conflict, NotFound, ProviderUnavailable
from app.core.tenancy import TenantRepository
from app.core.timefmt import local, org_zone
from app.jobs.dispatch import enqueue, job
from app.modules.consultations.models import Consultation
from app.modules.documents import lifecycle
from app.modules.documents.service import store_generated_pdf
from app.modules.organizations.branding import letterhead
from app.modules.organizations.models import Organization
from app.modules.patients.models import Patient, PatientAllergy, PatientMedication
from app.modules.patients.service import age_years, full_name
from app.modules.scribe import prompt
from app.modules.scribe.models import ClinicalNote
from app.modules.scribe.schemas import (
    SECTION_KEYS,
    SECTIONS,
    NoteItem,
    NoteOut,
    ScribeDraft,
    ScribeExtraction,
)
from app.modules.scribe.validator import Segment, validate
from app.modules.translation.models import Transcript, Translation
from app.modules.users.models import Doctor, User
from app.pdf.render import NoteSectionView, NoteView, render_clinical_note

log = structlog.get_logger(__name__)
DOC_TYPE: lifecycle.DocType = "clinical_note"


class NoteRepository(TenantRepository[ClinicalNote]):
    model = ClinicalNote


async def get_note(
    session: AsyncSession, org_id: uuid.UUID, note_id: uuid.UUID, *, for_update: bool = False
) -> ClinicalNote:
    note = await NoteRepository(session, org_id).get(note_id, for_update=for_update)
    if note is None:
        raise NotFound("Note not found")
    return note


def to_out(note: ClinicalNote) -> NoteOut:
    return NoteOut(
        id=note.id,
        consultation_id=note.consultation_id,
        patient_id=note.patient_id,
        status=note.status,
        current_version=note.current_version,
        language=note.language,
        content=ScribeDraft.model_validate(note.content or {}).normalized(),
        ai_generated=note.ai_generated,
        ai_meta=note.ai_meta,
        generation_status=note.generation_status,
        generation_error=note.generation_error,
        approved_by=note.approved_by,
        approved_at=note.approved_at,
        rejection_reason=note.rejection_reason,
        amends_note_id=note.amends_note_id,
        pdf_document_id=note.pdf_document_id,
        created_at=note.created_at,
        updated_at=note.updated_at,
    )


# --- inputs for the model --------------------------------------------------------------------------


async def _segments(session: AsyncSession, c: Consultation) -> tuple[list[dict[str, Any]], list[Segment]]:
    rows = (
        await session.execute(
            select(Transcript, Translation)
            .outerjoin(Translation, Translation.transcript_id == Transcript.id)
            .where(
                Transcript.organization_id == c.organization_id,
                Transcript.translation_session_id == c.translation_session_id,
            )
            .order_by(Transcript.sequence)
        )
    ).all()
    for_model: list[dict[str, Any]] = []
    for_validation: list[Segment] = []
    for t, tr in rows:
        text = t.corrected_text or t.clean_text or t.text  # the correction, else the clean line
        entry: dict[str, Any] = {
            "id": str(t.id),
            "speaker": t.speaker_role,
            "language": t.language,
            "text": text,
        }
        texts = [t.text, text]
        if tr is not None:
            translated = tr.corrected_text or tr.translated_text
            entry[f"translation_{tr.target_language}"] = translated
            texts.append(translated)
        for_model.append(entry)
        for_validation.append(Segment(id=str(t.id), speaker=t.speaker_role, texts=tuple(texts)))
    return for_model, for_validation


async def _patient_context(session: AsyncSession, org_id: uuid.UUID, patient_id: uuid.UUID) -> dict[str, Any]:
    """Pseudonymous context only: no name, phone, address or identifiers are sent to the model."""
    p = await session.get(Patient, patient_id)
    allergies = (
        (
            await session.execute(
                select(PatientAllergy.substance_text).where(
                    PatientAllergy.organization_id == org_id,
                    PatientAllergy.patient_id == patient_id,
                    PatientAllergy.deleted_at.is_(None),
                    PatientAllergy.clinical_status == "active",
                )
            )
        )
        .scalars()
        .all()
    )
    meds = (
        (
            await session.execute(
                select(PatientMedication.name_text).where(
                    PatientMedication.organization_id == org_id,
                    PatientMedication.patient_id == patient_id,
                    PatientMedication.deleted_at.is_(None),
                    PatientMedication.status == "active",
                )
            )
        )
        .scalars()
        .all()
    )
    years, _ = age_years(p) if p else (None, False)
    return {
        "age_years": years,
        "gender": p.gender if p else None,
        "recorded_allergies": list(allergies),
        "recorded_active_medications": list(meds),
    }


def _dev_mock_output(segments: list[dict[str, Any]], language: str) -> dict[str, Any]:
    """Development-only mock: copies patient statements verbatim into HPI. Never invents content."""
    items = []
    for s in segments:
        if s["speaker"] != "patient":
            continue
        text = s.get(f"translation_{language}") or s["text"]
        items.append(
            {
                "section": "history_of_present_illness",
                "text": f"[MOCK] {text}",
                "provenance": "patient_reported",
                "source_segment_ids": [s["id"]],
            }
        )
    return {"items": items, "suggestions": []}


async def _extract(
    session: AsyncSession,
    c: Consultation,
    user_id: uuid.UUID,
    *,
    language: str,
    only_section: str | None = None,
    locked: list[dict[str, Any]] | None = None,
) -> tuple[ScribeDraft, dict[str, Any]]:
    model_segments, validation_segments = await _segments(session, c)
    if not model_segments:
        raise AppError("Nothing was recorded in this consultation, so there is nothing to document.")
    inputs = LLMInputs(
        instructions=prompt.SYSTEM_PROMPT,
        data=prompt.build_data(
            segments=model_segments,
            documentation_language=language,
            patient_context=await _patient_context(session, c.organization_id, c.patient_id),
            only_section=only_section,
            locked_items=locked,
        ),
        max_output_tokens=16000,
        mock_output=_dev_mock_output(model_segments, language),
    )
    task = "scribe_section" if only_section else "scribe_extract"
    ctx = AICallContext(
        organization_id=c.organization_id,
        user_id=user_id,
        session=session,
        task=task,
        language=language,
        resource_type="consultation",
        resource_id=c.id,
    )
    result = await ai.call(
        Capability.LLM, lambda p: p.generate_structured(task, ScribeExtraction, inputs), ctx=ctx
    )
    draft, stats = validate(result.output, validation_segments, only_section=only_section)
    meta = {
        "provider": result.meta.provider,
        "model": result.meta.model,
        "is_mock": result.meta.is_mock,
        "prompt_version": prompt.PROMPT_VERSION,
        "latency_ms": result.meta.latency_ms,
        "validation": stats.as_dict(),
        "segments": len(model_segments),
    }
    return draft, meta


# --- generation job --------------------------------------------------------------------------------


async def start_generation(session: AsyncSession, c: Consultation, user_id: uuid.UUID) -> ClinicalNote:
    if c.status != "completed":
        raise Conflict("Stop the consultation before generating the note.")
    note = ClinicalNote(
        organization_id=c.organization_id,
        consultation_id=c.id,
        patient_id=c.patient_id,
        author_user_id=c.doctor_user_id,
        status="draft",
        language=c.doctor_language,
        content=ScribeDraft().normalized().model_dump(mode="json"),
        generation_status="pending",
    )
    session.add(note)
    await session.flush()
    await session.commit()  # the job runs in its own transaction and must see the row
    await set_tenant(session, c.organization_id)  # commit ended the transaction-local tenant binding (RLS)
    await enqueue(
        "scribe.generate",
        {"note_id": str(note.id), "org_id": str(c.organization_id), "user_id": str(user_id)},
    )
    return note


@job("scribe.generate")
async def generate_job(payload: dict[str, Any]) -> None:
    org_id, note_id, user_id = (uuid.UUID(payload[k]) for k in ("org_id", "note_id", "user_id"))
    async with get_sessionmaker()() as session:
        await set_tenant(session, org_id)
        note = await get_note(session, org_id, note_id, for_update=True)
        if note.generation_status not in ("pending", "failed"):
            return  # duplicate delivery
        note.generation_status, note.generation_error = "running", None
        await session.commit()

    async with get_sessionmaker()() as session:
        await set_tenant(session, org_id)
        note = await get_note(session, org_id, note_id, for_update=True)
        c = await session.get(Consultation, note.consultation_id)
        assert c is not None
        try:
            draft, meta = await _extract(session, c, user_id, language=note.language)
        except (ProviderError, AppError) as exc:
            await session.rollback()
            await set_tenant(session, org_id)
            note = await get_note(session, org_id, note_id, for_update=True)
            note.generation_status = "failed"
            note.generation_error = (
                exc.detail
                if isinstance(exc, AppError)
                else "The AI service could not draft this note. Retry, or write the note manually."
            )
            await session.commit()
            log.warning("scribe_generation_failed", error_type=type(exc).__name__)
            return
        note.content = draft.model_dump(mode="json")
        note.ai_meta = meta
        note.generation_status = "succeeded"
        await lifecycle.snapshot(
            session, note, DOC_TYPE, "ai_generated", None, f"Drafted by {meta['provider']}/{meta['model']}"
        )
        await session.commit()


# --- doctor edits ----------------------------------------------------------------------------------


def _merge_edit_flags(old: ScribeDraft, new: ScribeDraft) -> ScribeDraft:
    """Server decides which items the doctor changed (never trusts client flags)."""
    previous = {item.id: item for sec in old.sections.values() for item in sec.items}
    for key, section in new.sections.items():
        for item in section.items:
            if item.provenance == "ai_suggestion":
                raise AppError(f"AI suggestions must be accepted before they appear in '{key}'.")
            before = previous.get(item.id)
            if before is None:
                item.ai_generated, item.edited_by_doctor = False, True
                if item.provenance not in ("patient_reported", "doctor_observed", "doctor_confirmed"):
                    item.provenance = "doctor_confirmed"
            elif before.text != item.text or before.provenance != item.provenance:
                item.ai_generated, item.edited_by_doctor = before.ai_generated, True
                item.source_segment_ids = before.source_segment_ids
            else:
                item.ai_generated, item.edited_by_doctor = before.ai_generated, before.edited_by_doctor
                item.source_segment_ids = before.source_segment_ids
    # Suggestions can't be invented or altered through a content update.
    new.ai_suggestions = old.ai_suggestions
    return new.normalized()


async def update(
    session: AsyncSession,
    note: ClinicalNote,
    user_id: uuid.UUID,
    content: ScribeDraft,
    if_match: str | None,
    summary: str | None,
) -> None:
    lifecycle.check_if_match(note, if_match)
    lifecycle.ensure_draft(note)
    if note.generation_status in ("pending", "running"):
        raise Conflict("The AI draft is still being generated.")
    merged = _merge_edit_flags(ScribeDraft.model_validate(note.content), content)
    note.content = merged.model_dump(mode="json")
    await lifecycle.snapshot(session, note, DOC_TYPE, "human_edit", user_id, summary or "Edited by doctor")


async def regenerate_section(
    session: AsyncSession, note: ClinicalNote, user_id: uuid.UUID, section: str, if_match: str | None
) -> None:
    if section not in SECTION_KEYS:
        raise NotFound("Unknown section")
    lifecycle.check_if_match(note, if_match)
    lifecycle.ensure_draft(note)
    c = await session.get(Consultation, note.consultation_id)
    assert c is not None
    current = ScribeDraft.model_validate(note.content)
    locked = [i for i in current.sections[section].items if i.edited_by_doctor]  # type: ignore[index]
    try:
        fresh, meta = await _extract(
            session,
            c,
            user_id,
            language=note.language,
            only_section=section,
            locked=[{"text": i.text, "provenance": i.provenance} for i in locked],
        )
    except ProviderError as exc:
        raise ProviderUnavailable(
            "The AI service could not regenerate this section. Please try again."
        ) from exc
    current.sections[section].items = [*locked, *fresh.sections[section].items]  # type: ignore[index]
    current.ai_suggestions = [
        s for s in current.ai_suggestions if s.section != section or s.state != "pending"
    ]
    current.ai_suggestions.extend(fresh.ai_suggestions)
    note.content = current.normalized().model_dump(mode="json")
    note.ai_meta = {**note.ai_meta, "last_section_regeneration": {"section": section, **meta}}
    await lifecycle.snapshot(
        session, note, DOC_TYPE, "ai_regenerated_section", user_id, f"Regenerated {section}"
    )


async def resolve_suggestion(
    session: AsyncSession,
    note: ClinicalNote,
    user_id: uuid.UUID,
    suggestion_id: str,
    accept: bool,
    if_match: str | None,
) -> None:
    lifecycle.check_if_match(note, if_match)
    lifecycle.ensure_draft(note)
    draft = ScribeDraft.model_validate(note.content)
    suggestion = next((s for s in draft.ai_suggestions if s.id == suggestion_id), None)
    if suggestion is None or suggestion.state != "pending":
        raise NotFound("Suggestion not found or already resolved")
    suggestion.state = "accepted" if accept else "dismissed"
    if accept:
        # Accepting is the doctor's confirmation: the item becomes doctor-confirmed, marked as AI-originated.
        draft.sections[suggestion.section].items.append(
            NoteItem(
                text=suggestion.text,
                provenance="doctor_confirmed",
                source_segment_ids=suggestion.source_segment_ids,
                ai_generated=True,
                edited_by_doctor=True,
            )
        )
    note.content = draft.normalized().model_dump(mode="json")
    await lifecycle.snapshot(
        session,
        note,
        DOC_TYPE,
        "human_edit",
        user_id,
        f"{'Accepted' if accept else 'Dismissed'} AI suggestion",
    )


# --- approval, rejection, amendment, PDF -----------------------------------------------------------


async def _note_view(session: AsyncSession, note: ClinicalNote) -> NoteView:
    c = await session.get(Consultation, note.consultation_id)
    p = await session.get(Patient, note.patient_id)
    org = await session.get(Organization, note.organization_id)
    author = await session.get(User, note.author_user_id)
    approver = await session.get(User, note.approved_by) if note.approved_by else None
    reg = (
        await session.execute(select(Doctor.registration_number).where(Doctor.user_id == note.author_user_id))
    ).scalar_one_or_none()
    assert c is not None
    assert p is not None
    assert org is not None
    assert author is not None
    years, estimated = age_years(p)
    draft = ScribeDraft.model_validate(note.content).normalized()
    sections = [
        NoteSectionView(title, [(i.text, i.provenance) for i in draft.sections[key].items])  # type: ignore[index]
        for key, title in SECTIONS
    ]
    age = f"{'~' if estimated else ''}{years} y" if years is not None else "age not recorded"
    return NoteView(
        letterhead=await letterhead(session, note.organization_id),
        organization_name=org.name,
        patient_name=full_name(p),
        patient_line=f"MRN {p.mrn} · {age} · {p.gender.capitalize()}",
        consultation_date=local(c.started_at or c.created_at, await org_zone(session, c.organization_id)),
        doctor_name=author.full_name,
        doctor_registration=reg,
        sections=sections,
        status=note.status,
        version=note.current_version,
        content_sha256=lifecycle.content_hash(note.content),
        approved_by=approver.full_name if approver else None,
        approved_at=note.approved_at,
        ai_generated=note.ai_generated,
    )


async def render_pdf(session: AsyncSession, note: ClinicalNote) -> bytes:
    return render_clinical_note(await _note_view(session, note))


async def approve(
    session: AsyncSession, note: ClinicalNote, user_id: uuid.UUID, if_match: str | None
) -> bool:
    if note.status == "approved":
        return False  # idempotent replay
    lifecycle.check_if_match(note, if_match)  # approve exactly the version the doctor reviewed
    if note.generation_status in ("pending", "running"):
        raise Conflict("The AI draft is still being generated.")
    await lifecycle.approve(session, note, DOC_TYPE, user_id)
    pdf = await render_pdf(session, note)
    c = await session.get(Consultation, note.consultation_id)
    doc = await store_generated_pdf(
        session,
        organization_id=note.organization_id,
        patient_id=note.patient_id,
        pdf=pdf,
        title=f"Consultation note {(c.started_at or utcnow()) if c else utcnow():%d %b %Y}",
        document_type="clinical_note_pdf",
        source_ref_type="clinical_note",
        source_ref_id=note.id,
        source_version=note.current_version,
        user_id=user_id,
        encounter_id=c.encounter_id if c else None,
        consultation_id=note.consultation_id,
    )
    note.pdf_document_id = doc.id
    return True


async def reject(session: AsyncSession, note: ClinicalNote, user_id: uuid.UUID, reason: str) -> None:
    await lifecycle.reject(session, note, DOC_TYPE, user_id, reason)


async def amend(session: AsyncSession, note: ClinicalNote, user_id: uuid.UUID) -> ClinicalNote:
    if note.status != "approved":
        raise Conflict("Only approved notes can be amended.")
    note.status = "amended"
    new = ClinicalNote(
        organization_id=note.organization_id,
        consultation_id=note.consultation_id,
        patient_id=note.patient_id,
        author_user_id=user_id,
        status="draft",
        language=note.language,
        content=note.content,
        ai_generated=note.ai_generated,
        ai_meta={**note.ai_meta, "amends_version": note.current_version},
        generation_status="succeeded",
        amends_note_id=note.id,
    )
    session.add(new)
    await session.flush()
    await lifecycle.snapshot(session, new, DOC_TYPE, "amendment", user_id, f"Amendment of note {note.id}")
    return new


async def list_queue(session: AsyncSession, org_id: uuid.UUID, user_id: uuid.UUID) -> list[ClinicalNote]:
    """Drafts awaiting review for this doctor."""
    return list(
        (
            await session.execute(
                NoteRepository(session, org_id)
                .query()
                .where(ClinicalNote.status == "draft", ClinicalNote.author_user_id == user_id)
                .order_by(ClinicalNote.created_at.desc())
                .limit(100)
            )
        )
        .scalars()
        .all()
    )
