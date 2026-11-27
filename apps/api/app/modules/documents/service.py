"""Medical documents: encrypted storage, listing and download."""

from __future__ import annotations

import uuid
from typing import Literal

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFound
from app.core.tenancy import TenantRepository
from app.modules.documents.models import MedicalDocument
from app.storage.objects import get_decrypted, put_encrypted


class DocumentRepository(TenantRepository[MedicalDocument]):
    model = MedicalDocument


async def store_generated_pdf(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
    patient_id: uuid.UUID,
    pdf: bytes,
    title: str,
    document_type: Literal["clinical_note_pdf", "prescription_pdf", "discharge_pdf"],
    source_ref_type: str,
    source_ref_id: uuid.UUID,
    source_version: int,
    user_id: uuid.UUID,
    encounter_id: uuid.UUID | None = None,
    consultation_id: uuid.UUID | None = None,
) -> MedicalDocument:
    stored = await put_encrypted(organization_id, "documents", pdf)
    doc = MedicalDocument(
        organization_id=organization_id,
        patient_id=patient_id,
        encounter_id=encounter_id,
        consultation_id=consultation_id,
        document_type=document_type,
        title=title,
        storage_key=stored.key,
        mime_type="application/pdf",
        size_bytes=stored.size_bytes,
        sha256=stored.sha256,
        wrapped_key=stored.wrapped_key,
        source="generated",
        source_ref_type=source_ref_type,
        source_ref_id=source_ref_id,
        source_version=source_version,
        uploaded_by=user_id,
    )
    session.add(doc)
    await session.flush()
    return doc


async def read(
    session: AsyncSession, org_id: uuid.UUID, document_id: uuid.UUID
) -> tuple[MedicalDocument, bytes]:
    doc = await DocumentRepository(session, org_id).get(document_id)
    if doc is None:
        raise NotFound("Document not found")
    return doc, await get_decrypted(doc.storage_key, doc.wrapped_key)
