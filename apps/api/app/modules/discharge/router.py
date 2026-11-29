"""Discharge summaries API. Thin: authorize, check If-Match, call the service, audit, return."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, File, Header, Request, Response, UploadFile, status
from sqlalchemy import select

from app.ai.interfaces import AudioInput
from app.core.deps import CurrentUser, TenantSession, require
from app.core.errors import AppError
from app.modules.audit.service import audit
from app.modules.auth.mfa import StepUp
from app.modules.billing.service import require_feature, require_quota
from app.modules.discharge import service
from app.modules.discharge.models import DischargeSummary
from app.modules.discharge.schemas import (
    DictationIn,
    DischargeCreate,
    DischargeOut,
    DischargeUpdate,
    RejectIn,
)
from app.modules.documents import lifecycle
from app.modules.patients.models import Patient
from app.modules.patients.service import full_name
from app.modules.users.departments import member_of

router = APIRouter(prefix="/discharge", tags=["discharge"])
Reader = Annotated[CurrentUser, Depends(require("patient:read"))]
Drafter = Annotated[CurrentUser, Depends(require("discharge:draft"))]
Approver = Annotated[CurrentUser, Depends(require("discharge:approve"))]
DocReader = Annotated[CurrentUser, Depends(require("document:read"))]
IfMatch = Annotated[str | None, Header(alias="If-Match")]
MAX_AUDIO_BYTES = 4 * 1024 * 1024
_ENCODINGS = {
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/webm": "webm_opus",
    "audio/ogg": "ogg_opus",
    "audio/mpeg": "mp3",
}


async def _out(
    session: TenantSession, ds: DischargeSummary, user: CurrentUser, response: Response | None = None
) -> DischargeOut:
    if response is not None:
        response.headers["ETag"] = f'"{ds.current_version}"'
    patient = (await session.execute(select(Patient).where(Patient.id == ds.patient_id))).scalar_one()
    content = service.draft_of(ds)
    if ds.status == "draft":
        # Show the record as it is now (e.g. a discharge recorded after drafting). Not saved: the stored
        # version changes only on edits, and approval rebuilds these sections again.
        await service.refresh_record_sections(session, ds, content, ds.author_user_id)
    return DischargeOut(
        id=ds.id,
        encounter_id=ds.encounter_id,
        patient_id=ds.patient_id,
        patient_name=full_name(patient),
        patient_mrn=patient.mrn,
        status=ds.status,
        current_version=ds.current_version,
        content=content,
        ai_meta=ds.ai_meta,
        generation_status=ds.generation_status,
        generation_error=ds.generation_error,
        signed_at=ds.signed_at,
        approved_at=ds.approved_at,
        pdf_document_id=ds.pdf_document_id,
        amends_id=ds.amends_id,
        created_at=ds.created_at,
        blockers=await service.blockers(session, ds, user.id),
    )


async def _audit(
    session: TenantSession, request: Request, user: CurrentUser, action: str, ds: DischargeSummary
) -> None:
    await audit(
        session,
        request=request,
        action=action,
        organization_id=user.org_id,
        actor_user_id=user.id,
        resource_type="discharge_summary",
        resource_id=ds.id,
        patient_id=ds.patient_id,
        metadata={"version": ds.current_version},
    )


async def _editable(
    session: TenantSession, user: CurrentUser, ds_id: uuid.UUID, if_match: str | None
) -> DischargeSummary:
    ds = await service.get(session, user.org_id, ds_id, lock=True)
    lifecycle.check_if_match(ds, if_match)
    return ds


@router.post(
    "",
    response_model=DischargeOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_feature("discharge_summaries"))],
)
async def create(
    data: DischargeCreate, request: Request, response: Response, user: Drafter, session: TenantSession
) -> DischargeOut:
    ds = await service.create(session, user.org_id, user.id, data.encounter_id)
    await _audit(session, request, user, "discharge.create", ds)
    return await _out(session, ds, user, response)


@router.get("", response_model=list[DischargeOut])
async def list_summaries(
    user: Reader,
    session: TenantSession,
    patient_id: uuid.UUID | None = None,
    encounter_id: uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
) -> list[DischargeOut]:
    stmt = select(DischargeSummary).where(DischargeSummary.organization_id == user.org_id)
    if department_id:
        stmt = stmt.where(member_of(DischargeSummary.author_user_id, department_id))
    if patient_id:
        stmt = stmt.where(DischargeSummary.patient_id == patient_id)
    if encounter_id:
        stmt = stmt.where(DischargeSummary.encounter_id == encounter_id)
    rows = (await session.execute(stmt.order_by(DischargeSummary.created_at.desc()).limit(100))).scalars()
    return [await _out(session, ds, user) for ds in rows]


@router.get("/{ds_id}", response_model=DischargeOut)
async def get(
    ds_id: uuid.UUID, request: Request, response: Response, user: Reader, session: TenantSession
) -> DischargeOut:
    ds = await service.get(session, user.org_id, ds_id)
    await _audit(session, request, user, "discharge.read", ds)
    return await _out(session, ds, user, response)


@router.post(
    "/{ds_id}/dictation", response_model=DischargeOut, dependencies=[Depends(require_quota("ai_llm_tokens"))]
)
async def dictate(
    ds_id: uuid.UUID,
    data: DictationIn,
    request: Request,
    response: Response,
    user: Drafter,
    session: TenantSession,
    if_match: IfMatch = None,
) -> DischargeOut:
    """The doctor's discharge instructions (typed or transcribed elsewhere): a citable source."""
    ds = await _editable(session, user, ds_id, if_match)
    await service.add_dictation(session, ds, user.id, data.text, "text")
    await _audit(session, request, user, "discharge.dictate", ds)
    return await _out(session, ds, user, response)


@router.post(
    "/{ds_id}/dictation/audio",
    response_model=DischargeOut,
    dependencies=[Depends(require_quota("ai_audio_minutes"))],
)
async def dictate_audio(
    ds_id: uuid.UUID,
    request: Request,
    response: Response,
    user: Drafter,
    session: TenantSession,
    file: Annotated[
        UploadFile, File(description="Discharge instructions: WAV, WebM/Ogg Opus or MP3, up to 60 s")
    ],
    if_match: IfMatch = None,
) -> DischargeOut:
    """Spoken discharge instructions: transcribed (audio is not stored), kept as a citable source."""
    from app.ai import service as ai
    from app.ai.interfaces import ASRHints, Capability
    from app.ai.service import AICallContext

    ds = await _editable(session, user, ds_id, if_match)
    data = await file.read(MAX_AUDIO_BYTES + 1)
    encoding = _ENCODINGS.get((file.content_type or "").split(";")[0].lower())
    if len(data) > MAX_AUDIO_BYTES or encoding is None:
        raise AppError("Upload up to 60 seconds of WAV, WebM/Ogg Opus or MP3 audio.")
    ctx = AICallContext(
        organization_id=user.org_id,
        user_id=user.id,
        session=session,
        task="discharge_dictation_asr",
        language="en",
        resource_type="discharge_summary",
        resource_id=ds.id,
    )
    audio = AudioInput(data=data, encoding=encoding)
    result = await ai.call(Capability.ASR, lambda p: p.transcribe(audio, "en", ASRHints()), ctx=ctx, key="en")
    if not result.text.strip():
        raise AppError("No speech was recognised. Please dictate again.")
    await service.add_dictation(session, ds, user.id, result.text, "voice")
    await _audit(session, request, user, "discharge.dictate", ds)
    return await _out(session, ds, user, response)


@router.post(
    "/{ds_id}/generate",
    response_model=DischargeOut,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_quota("ai_llm_tokens"))],
)
async def generate(
    ds_id: uuid.UUID,
    request: Request,
    response: Response,
    user: Drafter,
    session: TenantSession,
    if_match: IfMatch = None,
) -> DischargeOut:
    """Draft (or redraft) the AI sections from the cited sources. Doctor-written items are kept."""
    ds = await _editable(session, user, ds_id, if_match)
    await _audit(session, request, user, "discharge.generate", ds)
    await service.start_generation(session, ds, user.id)
    return await _out(session, ds, user, response)


@router.put("/{ds_id}", response_model=DischargeOut)
async def update(
    ds_id: uuid.UUID,
    data: DischargeUpdate,
    request: Request,
    response: Response,
    user: Drafter,
    session: TenantSession,
    if_match: IfMatch = None,
) -> DischargeOut:
    ds = await _editable(session, user, ds_id, if_match)
    await service.update(session, ds, user.id, data)
    await _audit(session, request, user, "discharge.edit", ds)
    return await _out(session, ds, user, response)


@router.post("/{ds_id}/approve", response_model=DischargeOut, dependencies=[StepUp])
async def approve(
    ds_id: uuid.UUID,
    request: Request,
    response: Response,
    user: Approver,
    session: TenantSession,
    if_match: IfMatch = None,
) -> DischargeOut:
    ds = await service.get(session, user.org_id, ds_id, lock=True)
    if ds.status != "approved":
        lifecycle.check_if_match(ds, if_match)
    if await service.approve(session, ds, user.id):
        await _audit(session, request, user, "discharge.approve", ds)
    return await _out(session, ds, user, response)


@router.post("/{ds_id}/reject", response_model=DischargeOut)
async def reject(
    ds_id: uuid.UUID,
    data: RejectIn,
    request: Request,
    response: Response,
    user: Approver,
    session: TenantSession,
) -> DischargeOut:
    ds = await service.get(session, user.org_id, ds_id, lock=True)
    await service.reject(session, ds, user.id, data.reason)
    await _audit(session, request, user, "discharge.reject", ds)
    return await _out(session, ds, user, response)


@router.post("/{ds_id}/amend", response_model=DischargeOut, status_code=status.HTTP_201_CREATED)
async def amend(
    ds_id: uuid.UUID, request: Request, response: Response, user: Approver, session: TenantSession
) -> DischargeOut:
    ds = await service.get(session, user.org_id, ds_id, lock=True)
    new = await service.amend(session, ds, user.id)
    await _audit(session, request, user, "discharge.amend", new)
    return await _out(session, new, user, response)


@router.get("/{ds_id}/versions")
async def versions(ds_id: uuid.UUID, user: Reader, session: TenantSession) -> list[dict[str, object]]:
    ds = await service.get(session, user.org_id, ds_id)
    return [
        {
            "version": v.version,
            "status": v.status,
            "change_origin": v.change_origin,
            "change_summary": v.change_summary,
            "content_sha256": v.content_sha256,
            "created_at": v.created_at,
        }
        for v in await lifecycle.versions(session, user.org_id, "discharge_summary", ds.id)
    ]


@router.get("/{ds_id}/pdf", response_class=Response, responses={200: {"content": {"application/pdf": {}}}})
async def pdf(ds_id: uuid.UUID, request: Request, user: DocReader, session: TenantSession) -> Response:
    from app.modules.documents import service as documents

    ds = await service.get(session, user.org_id, ds_id)
    if ds.status in ("approved", "amended") and ds.pdf_document_id:
        _, content = await documents.read(session, user.org_id, ds.pdf_document_id)
    else:
        content = await service.render_pdf(session, ds)
    await _audit(session, request, user, "discharge.pdf", ds)
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="discharge-summary-v{ds.current_version}.pdf"'},
    )
