"""Prescriptions API. Thin: authorize, check If-Match, call the service, audit, return."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Header, Request, Response, UploadFile, status
from sqlalchemy import select

from app.ai.interfaces import AudioInput
from app.core.deps import CurrentUser, TenantSession, require
from app.core.errors import AppError
from app.core.languages import Language
from app.modules.audit.service import audit
from app.modules.auth.mfa import StepUp
from app.modules.billing.service import require_feature, require_quota
from app.modules.documents import lifecycle
from app.modules.patients.models import Patient
from app.modules.patients.service import full_name
from app.modules.prescriptions import service
from app.modules.prescriptions.models import Prescription
from app.modules.prescriptions.schemas import (
    AcknowledgeIn,
    DictationIn,
    RejectIn,
    ResolveIn,
    RxCreate,
    RxOut,
    RxUpdate,
    TemplateIn,
    TemplateOut,
)
from app.modules.users.departments import member_of

router = APIRouter(prefix="/prescriptions", tags=["prescriptions"])
Reader = Annotated[CurrentUser, Depends(require("patient:read"))]
Drafter = Annotated[CurrentUser, Depends(require("rx:draft"))]
Signer = Annotated[CurrentUser, Depends(require("rx:sign"))]
DocReader = Annotated[CurrentUser, Depends(require("document:read"))]
IfMatch = Annotated[str | None, Header(alias="If-Match")]

MAX_AUDIO_BYTES = 4 * 1024 * 1024
_ENCODINGS = {
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/wave": "wav",
    "audio/webm": "webm_opus",
    "audio/ogg": "ogg_opus",
    "audio/mpeg": "mp3",
}


async def _out(
    session: TenantSession, rx: Prescription, user: CurrentUser, response: Response | None = None
) -> RxOut:
    if response is not None:
        response.headers["ETag"] = f'"{rx.current_version}"'
    blockers = await service.doctor_blockers(session, user.id) if rx.status == "draft" else []
    patient = (await session.execute(select(Patient).where(Patient.id == rx.patient_id))).scalar_one()
    return RxOut(
        id=rx.id,
        patient_name=full_name(patient),
        patient_mrn=patient.mrn,
        patient_id=rx.patient_id,
        consultation_id=rx.consultation_id,
        encounter_id=rx.encounter_id,
        status=rx.status,
        current_version=rx.current_version,
        content=service.content_of(rx),
        ai_meta=rx.ai_meta,
        signed_at=rx.signed_at,
        approved_at=rx.approved_at,
        approved_by=rx.approved_by,
        pdf_document_id=rx.pdf_document_id,
        amends_prescription_id=rx.amends_prescription_id,
        created_at=rx.created_at,
        summary=service.summary(rx, blockers),
    )


async def _audit(
    session: TenantSession, request: Request, user: CurrentUser, action: str, rx: Prescription, **meta: object
) -> None:
    await audit(
        session,
        request=request,
        action=action,
        organization_id=user.org_id,
        actor_user_id=user.id,
        resource_type="prescription",
        resource_id=rx.id,
        patient_id=rx.patient_id,
        metadata={"version": rx.current_version, **meta},
    )


async def _editable(
    session: TenantSession, user: CurrentUser, rx_id: uuid.UUID, if_match: str | None
) -> Prescription:
    rx = await service.get(session, user.org_id, rx_id, lock=True)
    lifecycle.check_if_match(rx, if_match)
    return rx


@router.post(
    "",
    response_model=RxOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_feature("prescriptions"))],
)
async def create(
    data: RxCreate, request: Request, response: Response, user: Drafter, session: TenantSession
) -> RxOut:
    rx = await service.create(
        session, user.org_id, user.id, data.patient_id, data.consultation_id, data.encounter_id
    )
    await _audit(session, request, user, "prescription.create", rx)
    return await _out(session, rx, user, response)


@router.get("", response_model=list[RxOut])
async def list_prescriptions(
    request: Request,
    user: Reader,
    session: TenantSession,
    patient_id: uuid.UUID | None = None,
    consultation_id: uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
    limit: int = 50,
) -> list[RxOut]:
    stmt = select(Prescription).where(Prescription.organization_id == user.org_id)
    if department_id:
        stmt = stmt.where(member_of(Prescription.author_user_id, department_id))
    if patient_id:
        stmt = stmt.where(Prescription.patient_id == patient_id)
    if consultation_id:
        stmt = stmt.where(Prescription.consultation_id == consultation_id)
    rows = (
        await session.execute(stmt.order_by(Prescription.created_at.desc()).limit(min(limit, 200)))
    ).scalars()
    out = [await _out(session, rx, user) for rx in rows]
    if patient_id:
        await audit(
            session,
            request=request,
            action="prescription.list",
            organization_id=user.org_id,
            actor_user_id=user.id,
            resource_type="patient",
            resource_id=patient_id,
            patient_id=patient_id,
        )
    return out


@router.get("/templates", response_model=list[TemplateOut])
async def list_templates(user: Drafter, session: TenantSession) -> list[TemplateOut]:
    return [
        TemplateOut.model_validate(t) for t in await service.list_templates(session, user.org_id, user.id)
    ]


@router.post("/templates", response_model=TemplateOut, status_code=status.HTTP_201_CREATED)
async def save_template(data: TemplateIn, user: Drafter, session: TenantSession) -> TemplateOut:
    rx = await service.get(session, user.org_id, data.prescription_id)
    return TemplateOut.model_validate(
        await service.save_template(session, rx, user.id, data.name, data.shared)
    )


@router.get("/{rx_id}", response_model=RxOut)
async def get(
    rx_id: uuid.UUID, request: Request, response: Response, user: Reader, session: TenantSession
) -> RxOut:
    rx = await service.get(session, user.org_id, rx_id)
    await _audit(session, request, user, "prescription.read", rx)
    return await _out(session, rx, user, response)


@router.post(
    "/{rx_id}/dictation", response_model=RxOut, dependencies=[Depends(require_quota("ai_llm_tokens"))]
)
async def dictate_text(
    rx_id: uuid.UUID,
    data: DictationIn,
    request: Request,
    response: Response,
    user: Drafter,
    session: TenantSession,
    if_match: IfMatch = None,
) -> RxOut:
    """Typed (or externally transcribed) dictation. The doctor's text is parsed into items."""
    rx = await _editable(session, user, rx_id, if_match)
    await service.add_dictation(session, rx, user.id, data.text, data.language, "text")
    await _audit(session, request, user, "prescription.dictate", rx, input_mode="text")
    return await _out(session, rx, user, response)


@router.post(
    "/{rx_id}/dictation/audio",
    response_model=RxOut,
    dependencies=[Depends(require_quota("ai_audio_minutes"))],
)
async def dictate_audio(
    rx_id: uuid.UUID,
    request: Request,
    response: Response,
    user: Drafter,
    session: TenantSession,
    file: Annotated[UploadFile, File(description="The dictation: WAV, WebM/Ogg Opus or MP3, up to 60 s")],
    language: Annotated[Language, Form()] = "en",
    if_match: IfMatch = None,
) -> RxOut:
    """Spoken dictation: transcribed (audio is not stored), then parsed into items."""
    rx = await _editable(session, user, rx_id, if_match)
    data = await file.read(MAX_AUDIO_BYTES + 1)
    if len(data) > MAX_AUDIO_BYTES:
        raise AppError("The recording is too long. Dictate up to 60 seconds at a time.")
    encoding = _ENCODINGS.get((file.content_type or "").split(";")[0].lower())
    if encoding is None:
        raise AppError("Unsupported audio type. Use WAV, WebM/Ogg Opus or MP3.")
    text, meta = await service.transcribe(
        session, rx, user.id, AudioInput(data=data, encoding=encoding), language
    )
    await service.add_dictation(session, rx, user.id, text, language, "voice", meta)
    await _audit(session, request, user, "prescription.dictate", rx, input_mode="voice")
    return await _out(session, rx, user, response)


@router.put("/{rx_id}", response_model=RxOut)
async def update(
    rx_id: uuid.UUID,
    data: RxUpdate,
    request: Request,
    response: Response,
    user: Drafter,
    session: TenantSession,
    if_match: IfMatch = None,
) -> RxOut:
    rx = await _editable(session, user, rx_id, if_match)
    await service.update(session, rx, user.id, data)
    await _audit(session, request, user, "prescription.edit", rx)
    return await _out(session, rx, user, response)


@router.post("/{rx_id}/items/{item_id}/clarifications/{clarification_id}/resolve", response_model=RxOut)
async def resolve(
    rx_id: uuid.UUID,
    item_id: str,
    clarification_id: str,
    data: ResolveIn,
    request: Request,
    response: Response,
    user: Drafter,
    session: TenantSession,
    if_match: IfMatch = None,
) -> RxOut:
    rx = await _editable(session, user, rx_id, if_match)
    await service.resolve(session, rx, user.id, item_id, clarification_id, data.option_index)
    await _audit(session, request, user, "prescription.clarify", rx, item_id=item_id)
    return await _out(session, rx, user, response)


@router.post("/{rx_id}/items/{item_id}/verify", response_model=RxOut)
async def verify_item(
    rx_id: uuid.UUID,
    item_id: str,
    request: Request,
    response: Response,
    user: Signer,
    session: TenantSession,
    if_match: IfMatch = None,
) -> RxOut:
    rx = await _editable(session, user, rx_id, if_match)
    await service.verify_item(session, rx, user.id, item_id)
    await _audit(session, request, user, "prescription.verify_item", rx, item_id=item_id)
    return await _out(session, rx, user, response)


@router.post("/{rx_id}/items/{item_id}/warnings/{warning_id}/acknowledge", response_model=RxOut)
async def acknowledge(
    rx_id: uuid.UUID,
    item_id: str,
    warning_id: str,
    data: AcknowledgeIn,
    request: Request,
    response: Response,
    user: Signer,
    session: TenantSession,
    if_match: IfMatch = None,
) -> RxOut:
    """Override a hard warning (e.g. a recorded allergy) with a reason. Audited."""
    rx = await _editable(session, user, rx_id, if_match)
    await service.acknowledge(session, rx, user.id, item_id, warning_id, data.reason)
    await _audit(
        session, request, user, "prescription.override_warning", rx, item_id=item_id, warning_id=warning_id
    )
    return await _out(session, rx, user, response)


@router.post("/{rx_id}/approve", response_model=RxOut, dependencies=[StepUp])
async def approve(
    rx_id: uuid.UUID,
    request: Request,
    response: Response,
    user: Signer,
    session: TenantSession,
    if_match: IfMatch = None,
) -> RxOut:
    """Sign and approve exactly the version the doctor reviewed (If-Match). Idempotent."""
    rx = await service.get(session, user.org_id, rx_id, lock=True)
    if rx.status != "approved":
        lifecycle.check_if_match(rx, if_match)
    if await service.approve(session, rx, user.id):
        await _audit(session, request, user, "prescription.approve", rx)
    return await _out(session, rx, user, response)


@router.post("/{rx_id}/reject", response_model=RxOut)
async def reject(
    rx_id: uuid.UUID,
    data: RejectIn,
    request: Request,
    response: Response,
    user: Signer,
    session: TenantSession,
) -> RxOut:
    rx = await service.get(session, user.org_id, rx_id, lock=True)
    await service.reject(session, rx, user.id, data.reason)
    await _audit(session, request, user, "prescription.reject", rx)
    return await _out(session, rx, user, response)


@router.post("/{rx_id}/amend", response_model=RxOut, status_code=status.HTTP_201_CREATED)
async def amend(
    rx_id: uuid.UUID, request: Request, response: Response, user: Signer, session: TenantSession
) -> RxOut:
    rx = await service.get(session, user.org_id, rx_id, lock=True)
    new = await service.amend(session, rx, user.id)
    await _audit(session, request, user, "prescription.amend", new, amends=str(rx.id))
    return await _out(session, new, user, response)


@router.post("/{rx_id}/apply-template/{template_id}", response_model=RxOut)
async def apply_template(
    rx_id: uuid.UUID,
    template_id: uuid.UUID,
    request: Request,
    response: Response,
    user: Drafter,
    session: TenantSession,
    if_match: IfMatch = None,
) -> RxOut:
    rx = await _editable(session, user, rx_id, if_match)
    template = await service.get_template(session, user.org_id, user.id, template_id)
    await service.apply_template(session, rx, user.id, template)
    await _audit(session, request, user, "prescription.apply_template", rx, template_id=str(template_id))
    return await _out(session, rx, user, response)


@router.get("/{rx_id}/versions")
async def versions(rx_id: uuid.UUID, user: Reader, session: TenantSession) -> list[dict[str, object]]:
    rx = await service.get(session, user.org_id, rx_id)
    return [
        {
            "version": v.version,
            "status": v.status,
            "change_origin": v.change_origin,
            "change_summary": v.change_summary,
            "changed_by": v.changed_by,
            "content_sha256": v.content_sha256,
            "created_at": v.created_at,
        }
        for v in await lifecycle.versions(session, user.org_id, "prescription", rx.id)
    ]


@router.get("/{rx_id}/pdf", response_class=Response, responses={200: {"content": {"application/pdf": {}}}})
async def pdf(rx_id: uuid.UUID, request: Request, user: DocReader, session: TenantSession) -> Response:
    """Approved: the stored, signed PDF. Draft: rendered with a DRAFT watermark."""
    from app.modules.documents import service as documents

    rx = await service.get(session, user.org_id, rx_id)
    if rx.status in ("approved", "amended") and rx.pdf_document_id:
        _, content = await documents.read(session, user.org_id, rx.pdf_document_id)
    else:
        content = await service.render_pdf(session, rx)
    await _audit(session, request, user, "prescription.pdf", rx)
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="prescription-v{rx.current_version}.pdf"'},
    )
