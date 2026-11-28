"""Medical scribe API. Every edit/approval requires If-Match: the version the doctor actually reviewed."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request, Response, status

from app.core.deps import CurrentUser, TenantSession, require
from app.modules.audit.service import audit
from app.modules.auth.mfa import StepUp
from app.modules.billing.service import require_feature, require_quota
from app.modules.consultations import service as consultations
from app.modules.documents import lifecycle
from app.modules.documents.service import read as read_document
from app.modules.scribe import service
from app.modules.scribe.schemas import (
    GenerateRequest,
    NoteOut,
    NoteUpdate,
    RejectRequest,
    ScribeDraft,
    VersionOut,
)

router = APIRouter(prefix="/scribe", tags=["scribe"])
Reader = Annotated[CurrentUser, Depends(require("patient:read"))]
Editor = Annotated[CurrentUser, Depends(require("note:edit"))]
Approver = Annotated[CurrentUser, Depends(require("note:approve"))]
DocReader = Annotated[CurrentUser, Depends(require("document:read"))]
IfMatch = Annotated[str | None, Header(alias="If-Match")]


def _etag(response: Response, note_version: int) -> None:
    response.headers["ETag"] = f'"{note_version}"'


async def _audit(
    session: TenantSession,
    request: Request,
    user: CurrentUser,
    action: str,
    note_id: uuid.UUID,
    patient_id: uuid.UUID,
    **meta: object,
) -> None:
    await audit(
        session,
        request=request,
        action=action,
        organization_id=user.org_id,
        actor_user_id=user.id,
        resource_type="clinical_note",
        resource_id=note_id,
        patient_id=patient_id,
        metadata=dict(meta),
    )


@router.post(
    "/generate",
    response_model=NoteOut,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_feature("scribe")), Depends(require_quota("ai_llm_tokens"))],
)
async def generate(data: GenerateRequest, request: Request, user: Editor, session: TenantSession) -> NoteOut:
    c = await consultations.get(session, user.org_id, data.consultation_id)
    note = await service.start_generation(session, c, user.id)
    await _audit(session, request, user, "note.generate", note.id, note.patient_id)
    return service.to_out(note)


@router.get("/queue", response_model=list[NoteOut])
async def queue(user: Editor, session: TenantSession) -> list[NoteOut]:
    return [service.to_out(n) for n in await service.list_queue(session, user.org_id, user.id)]


@router.get("/{note_id}", response_model=NoteOut)
async def get(
    note_id: uuid.UUID, request: Request, response: Response, user: Reader, session: TenantSession
) -> NoteOut:
    note = await service.get_note(session, user.org_id, note_id)
    await _audit(session, request, user, "note.read", note.id, note.patient_id)
    _etag(response, note.current_version)
    return service.to_out(note)


@router.put("/{note_id}", response_model=NoteOut)
async def update(
    note_id: uuid.UUID,
    data: NoteUpdate,
    request: Request,
    response: Response,
    user: Editor,
    session: TenantSession,
    if_match: IfMatch = None,
) -> NoteOut:
    note = await service.get_note(session, user.org_id, note_id, for_update=True)
    await service.update(session, note, user.id, data.content, if_match, data.change_summary)
    await _audit(session, request, user, "note.edit", note.id, note.patient_id, version=note.current_version)
    _etag(response, note.current_version)
    return service.to_out(note)


@router.post(
    "/{note_id}/sections/{section}/regenerate",
    response_model=NoteOut,
    dependencies=[Depends(require_quota("ai_llm_tokens"))],
)
async def regenerate(
    note_id: uuid.UUID,
    section: str,
    request: Request,
    response: Response,
    user: Editor,
    session: TenantSession,
    if_match: IfMatch = None,
) -> NoteOut:
    note = await service.get_note(session, user.org_id, note_id, for_update=True)
    await service.regenerate_section(session, note, user.id, section, if_match)
    await _audit(session, request, user, "note.regenerate_section", note.id, note.patient_id, section=section)
    _etag(response, note.current_version)
    return service.to_out(note)


@router.post("/{note_id}/suggestions/{suggestion_id}/accept", response_model=NoteOut)
async def accept_suggestion(
    note_id: uuid.UUID,
    suggestion_id: str,
    request: Request,
    response: Response,
    user: Editor,
    session: TenantSession,
    if_match: IfMatch = None,
) -> NoteOut:
    note = await service.get_note(session, user.org_id, note_id, for_update=True)
    await service.resolve_suggestion(session, note, user.id, suggestion_id, True, if_match)
    await _audit(session, request, user, "note.suggestion_accept", note.id, note.patient_id)
    _etag(response, note.current_version)
    return service.to_out(note)


@router.post("/{note_id}/suggestions/{suggestion_id}/dismiss", response_model=NoteOut)
async def dismiss_suggestion(
    note_id: uuid.UUID,
    suggestion_id: str,
    request: Request,
    response: Response,
    user: Editor,
    session: TenantSession,
    if_match: IfMatch = None,
) -> NoteOut:
    note = await service.get_note(session, user.org_id, note_id, for_update=True)
    await service.resolve_suggestion(session, note, user.id, suggestion_id, False, if_match)
    await _audit(session, request, user, "note.suggestion_dismiss", note.id, note.patient_id)
    _etag(response, note.current_version)
    return service.to_out(note)


@router.post("/{note_id}/approve", response_model=NoteOut, dependencies=[StepUp])
async def approve(
    note_id: uuid.UUID,
    request: Request,
    response: Response,
    user: Approver,
    session: TenantSession,
    if_match: IfMatch = None,
) -> NoteOut:
    note = await service.get_note(session, user.org_id, note_id, for_update=True)
    if await service.approve(session, note, user.id, if_match):
        await _audit(
            session, request, user, "note.approve", note.id, note.patient_id, version=note.current_version
        )
    _etag(response, note.current_version)
    return service.to_out(note)


@router.post("/{note_id}/reject", response_model=NoteOut)
async def reject(
    note_id: uuid.UUID, data: RejectRequest, request: Request, user: Approver, session: TenantSession
) -> NoteOut:
    note = await service.get_note(session, user.org_id, note_id, for_update=True)
    await service.reject(session, note, user.id, data.reason)
    await _audit(session, request, user, "note.reject", note.id, note.patient_id)
    return service.to_out(note)


@router.post("/{note_id}/amend", response_model=NoteOut, status_code=status.HTTP_201_CREATED)
async def amend(note_id: uuid.UUID, request: Request, user: Approver, session: TenantSession) -> NoteOut:
    note = await service.get_note(session, user.org_id, note_id, for_update=True)
    new = await service.amend(session, note, user.id)
    await _audit(session, request, user, "note.amend", new.id, new.patient_id, amends=str(note.id))
    return service.to_out(new)


@router.get("/{note_id}/versions", response_model=list[VersionOut])
async def versions(
    note_id: uuid.UUID, user: Reader, session: TenantSession, include_content: bool = False
) -> list[VersionOut]:
    note = await service.get_note(session, user.org_id, note_id)
    rows = await lifecycle.versions(session, user.org_id, "clinical_note", note.id)
    return [
        VersionOut(
            version=v.version,
            status=v.status,
            change_origin=v.change_origin,
            changed_by=v.changed_by,
            change_summary=v.change_summary,
            content_sha256=v.content_sha256,
            created_at=v.created_at,
            content=ScribeDraft.model_validate(v.content) if include_content else None,
        )
        for v in rows
    ]


@router.get("/{note_id}/pdf", response_class=Response, responses={200: {"content": {"application/pdf": {}}}})
async def pdf(note_id: uuid.UUID, request: Request, user: DocReader, session: TenantSession) -> Response:
    """Approved: the stored, final PDF. Draft: rendered on the fly with a DRAFT watermark (never stored)."""
    note = await service.get_note(session, user.org_id, note_id)
    if note.status in ("approved", "amended") and note.pdf_document_id:
        _, content = await read_document(session, user.org_id, note.pdf_document_id)
    else:
        content = await service.render_pdf(session, note)
    await _audit(session, request, user, "note.pdf_download", note.id, note.patient_id, status=note.status)
    return Response(
        content=content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="note-{note.id}-v{note.current_version}.pdf"',
            "Cache-Control": "no-store",
        },
    )
