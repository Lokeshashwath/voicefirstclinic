from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel

from app.core.deps import CurrentUser, TenantSession, require
from app.modules.audit.service import audit
from app.modules.documents import service
from app.modules.documents.models import MedicalDocument

router = APIRouter(prefix="/documents", tags=["documents"])
DocReader = Annotated[CurrentUser, Depends(require("document:read"))]


class DocumentOut(BaseModel):
    id: uuid.UUID
    patient_id: uuid.UUID
    consultation_id: uuid.UUID | None
    document_type: str
    title: str
    mime_type: str
    size_bytes: int
    sha256: str
    source: str
    source_ref_type: str | None
    source_ref_id: uuid.UUID | None
    source_version: int | None
    created_at: datetime


@router.get("", response_model=list[DocumentOut])
async def list_documents(
    user: DocReader, session: TenantSession, patient_id: uuid.UUID | None = None, limit: int = 100
) -> list[DocumentOut]:
    stmt = service.DocumentRepository(session, user.org_id).query()
    if patient_id:
        stmt = stmt.where(MedicalDocument.patient_id == patient_id)
    rows = (
        (await session.execute(stmt.order_by(MedicalDocument.created_at.desc()).limit(min(limit, 200))))
        .scalars()
        .all()
    )
    return [DocumentOut.model_validate(r, from_attributes=True) for r in rows]


@router.get(
    "/{document_id}/download",
    response_class=Response,
    responses={200: {"content": {"application/pdf": {}, "application/octet-stream": {}}}},
)
async def download(
    document_id: uuid.UUID, request: Request, user: DocReader, session: TenantSession
) -> Response:
    doc, content = await service.read(session, user.org_id, document_id)
    await audit(
        session,
        request=request,
        action="document.download",
        organization_id=user.org_id,
        actor_user_id=user.id,
        resource_type="medical_document",
        resource_id=doc.id,
        patient_id=doc.patient_id,
    )
    return Response(
        content=content,
        media_type=doc.mime_type,
        headers={
            "Content-Disposition": f'attachment; filename="{doc.document_type}-{doc.id}.pdf"',
            "Cache-Control": "no-store",
        },
    )
