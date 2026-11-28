"""Transactional outbox (ADR-0007): an approval and its sync jobs commit together, or not at all."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import utcnow
from app.core.errors import AppError, Conflict, NotFound
from app.integrations.canonical import DocType
from app.integrations.models import EhrConnection, SynchronizationJob
from app.modules.billing import service as billing
from app.modules.discharge.models import DischargeSummary
from app.modules.documents import lifecycle
from app.modules.organizations.models import Organization
from app.modules.prescriptions.models import Prescription
from app.modules.scribe.models import ClinicalNote

DOC_MODELS: dict[str, type[Any]] = {
    "clinical_note": ClinicalNote,
    "prescription": Prescription,
    "discharge_summary": DischargeSummary,
}
INTEGRATED_MODES = ("integrated", "hybrid")


def idempotency_key(connection_id: uuid.UUID, doc_type: str, doc_id: uuid.UUID, version: int) -> str:
    return f"{connection_id}:{doc_type}:{doc_id}:v{version}"


async def _insert_job(
    session: AsyncSession,
    conn: EhrConnection,
    doc_type: str,
    doc_id: uuid.UUID,
    version: int,
    approved_by: uuid.UUID,
) -> uuid.UUID:
    """Insert once per key. A duplicate approval replay finds the existing job instead of a second one."""
    key = idempotency_key(conn.id, doc_type, doc_id, version)
    stmt = (
        insert(SynchronizationJob)
        .values(
            id=uuid.uuid4(),
            organization_id=conn.organization_id,
            connection_id=conn.id,
            direction="outbound",
            operation="create",
            local_resource_type=doc_type,
            local_resource_id=doc_id,
            local_version=version,
            idempotency_key=key,
            status="pending",
            attempt_count=0,
            max_attempts=10,
            next_attempt_at=utcnow(),
            approved_by=approved_by,
            created_at=utcnow(),
        )
        .on_conflict_do_nothing(index_elements=["idempotency_key"])
        .returning(SynchronizationJob.id)
    )
    new_id = (await session.execute(stmt)).scalar_one_or_none()
    if new_id is not None:
        return new_id
    existing = (
        await session.execute(select(SynchronizationJob.id).where(SynchronizationJob.idempotency_key == key))
    ).scalar_one()
    return existing


async def on_document_approved(
    session: AsyncSession, doc: lifecycle.ClinicalDocument, doc_type: lifecycle.DocType, user_id: uuid.UUID
) -> None:
    """Approval hook. Runs inside the approval transaction; any failure here rolls the approval back."""
    org = await session.get(Organization, doc.organization_id)
    if org is None or org.operating_mode not in INTEGRATED_MODES:
        return
    if not await billing.can(session, doc.organization_id, "ehr_integration"):
        return  # not in the plan (or lapsed): approvals are never blocked, nothing is queued
    connections = (
        await session.execute(
            select(EhrConnection).where(
                EhrConnection.organization_id == doc.organization_id,
                EhrConnection.status.in_(("active", "error", "paused")),  # queued now, delivered once fixed
            )
        )
    ).scalars()
    for conn in connections:
        if conn.sync_policy.get(doc_type) != "auto_on_approval":
            continue
        if not conn.capabilities.get("outbound_documents"):
            continue
        await _insert_job(session, conn, doc_type, doc.id, doc.current_version, user_id)


def register() -> None:
    lifecycle.register_approval_hook(on_document_approved)


async def enqueue_manual(
    session: AsyncSession,
    org_id: uuid.UUID,
    conn: EhrConnection,
    doc_type: DocType,
    doc_id: uuid.UUID,
    user_id: uuid.UUID,
) -> uuid.UUID:
    if conn.organization_id != org_id:
        raise NotFound("Connection not found")
    if not conn.capabilities.get("outbound_documents"):
        raise Conflict("This connection cannot receive documents. Test it and check its capabilities.")
    model = DOC_MODELS[doc_type]
    doc = (
        await session.execute(select(model).where(model.organization_id == org_id, model.id == doc_id))
    ).scalar_one_or_none()
    if doc is None:
        raise NotFound("Document not found")
    if doc.status != "approved":
        raise AppError("Only approved documents can be sent to an EHR.", extra={"status": doc.status})
    return await _insert_job(session, conn, doc_type, doc.id, int(doc.current_version), user_id)
