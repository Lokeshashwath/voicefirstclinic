"""Shared lifecycle for clinical documents: notes (Phase 3), prescriptions and discharge summaries (Phase 4).

draft --approve--> approved --amend--> (new linked draft; the original becomes 'amended')
draft --reject---> rejected
Every save writes an immutable, hashed snapshot to clinical_document_versions (ADR-0006).
Approval always needs an authenticated human; AI jobs never approve.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Awaitable, Callable
from typing import Any, Literal, Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import utcnow
from app.core.errors import AppError, Conflict, VersionConflict
from app.modules.documents.models import ClinicalDocumentVersion

DocType = Literal["clinical_note", "prescription", "discharge_summary"]
Origin = Literal["ai_generated", "ai_regenerated_section", "human_edit", "approval", "rejection", "amendment"]


class PreconditionRequired(AppError):
    status_code, code, title = 428, "precondition_required", "If-Match header required"


class ClinicalDocument(Protocol):
    id: uuid.UUID
    organization_id: uuid.UUID
    status: str
    current_version: int
    content: dict[str, Any]
    approved_by: uuid.UUID | None
    approved_at: Any
    rejected_by: uuid.UUID | None
    rejected_at: Any
    rejection_reason: str | None


def content_hash(content: dict[str, Any]) -> str:
    canonical = json.dumps(content, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


async def snapshot(
    session: AsyncSession,
    doc: ClinicalDocument,
    doc_type: DocType,
    origin: Origin,
    user_id: uuid.UUID | None,
    summary: str | None = None,
) -> ClinicalDocumentVersion:
    doc.current_version += 1
    version = ClinicalDocumentVersion(
        organization_id=doc.organization_id,
        document_type=doc_type,
        document_id=doc.id,
        version=doc.current_version,
        status=doc.status,
        content=doc.content,
        content_sha256=content_hash(doc.content),
        change_origin=origin,
        changed_by=user_id,
        change_summary=(summary or "")[:300] or None,
    )
    session.add(version)
    await session.flush()
    return version


def check_if_match(doc: ClinicalDocument, if_match: str | None) -> None:
    if if_match is None:
        raise PreconditionRequired("Send If-Match with the version you edited, to avoid overwriting changes.")
    if if_match.strip('"W/ ') != str(doc.current_version):
        raise VersionConflict(
            "This document was changed by someone else. Reload to see the latest version.",
            extra={"current_version": doc.current_version},
        )


def ensure_draft(doc: ClinicalDocument) -> None:
    if doc.status != "draft":
        raise Conflict(
            f"This document is {doc.status} and can no longer be edited. Create an amendment instead."
        )


ApprovalHook = Callable[[AsyncSession, ClinicalDocument, DocType, uuid.UUID], Awaitable[None]]
_APPROVAL_HOOKS: list[ApprovalHook] = []


def register_approval_hook(hook: ApprovalHook) -> ApprovalHook:
    """Called in the approval transaction (e.g. the EHR outbox). Clinical code never imports its owner."""
    if hook not in _APPROVAL_HOOKS:
        _APPROVAL_HOOKS.append(hook)
    return hook


async def approve(
    session: AsyncSession, doc: ClinicalDocument, doc_type: DocType, user_id: uuid.UUID
) -> bool:
    """Returns False when already approved (idempotent replay), True when newly approved."""
    if doc.status == "approved":
        return False
    ensure_draft(doc)
    doc.status = "approved"
    doc.approved_by = user_id
    doc.approved_at = utcnow()
    await snapshot(session, doc, doc_type, "approval", user_id, "Approved")
    for hook in _APPROVAL_HOOKS:
        await hook(
            session, doc, doc_type, user_id
        )  # same transaction: a failing hook rolls back the approval
    return True


async def reject(
    session: AsyncSession, doc: ClinicalDocument, doc_type: DocType, user_id: uuid.UUID, reason: str
) -> None:
    ensure_draft(doc)
    doc.status = "rejected"
    doc.rejected_by = user_id
    doc.rejected_at = utcnow()
    doc.rejection_reason = reason
    await snapshot(session, doc, doc_type, "rejection", user_id, reason)


async def versions(
    session: AsyncSession, org_id: uuid.UUID, doc_type: DocType, doc_id: uuid.UUID
) -> list[ClinicalDocumentVersion]:
    return list(
        (
            await session.execute(
                select(ClinicalDocumentVersion)
                .where(
                    ClinicalDocumentVersion.organization_id == org_id,
                    ClinicalDocumentVersion.document_type == doc_type,
                    ClinicalDocumentVersion.document_id == doc_id,
                )
                .order_by(ClinicalDocumentVersion.version)
            )
        )
        .scalars()
        .all()
    )
