"""Data protection API: two-administrator deletion, legal hold, DPDP export and corrections, retention."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import BaseModel, ConfigDict, EmailStr, Field
from sqlalchemy import select

from app.core.db import utcnow
from app.core.deps import CurrentUser, TenantSession, require
from app.core.errors import AppError, Conflict, Forbidden, NotFound
from app.modules.audit.models import AuditLog
from app.modules.audit.service import audit
from app.modules.auth.mfa import StepUp
from app.modules.organizations.models import Organization
from app.modules.patients.models import Patient
from app.modules.privacy import service
from app.modules.privacy.models import CorrectionRequest, DataDeletionRequest

router = APIRouter(prefix="/privacy", tags=["privacy"])
OrgManager = Annotated[CurrentUser, Depends(require("org:manage"))]
Writer = Annotated[CurrentUser, Depends(require("patient:write"))]
Reader = Annotated[CurrentUser, Depends(require("patient:read"))]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


async def _patient(
    session: TenantSession, org_id: uuid.UUID, patient_id: uuid.UUID, *, include_deleted: bool = False
) -> Patient:
    p = (
        await session.execute(
            select(Patient).where(Patient.organization_id == org_id, Patient.id == patient_id)
        )
    ).scalar_one_or_none()
    if p is None or (p.deleted_at is not None and not include_deleted):
        raise NotFound("Patient not found")
    return p


# --- deletion ------------------------------------------------------------------------------------------


class Scope(Strict):
    audio: bool = False
    transcripts: bool = False
    documents: bool = False
    identity: bool = False


class DeletionIn(Strict):
    patient_id: uuid.UUID
    scope: Scope
    reason: str = Field(min_length=10, max_length=2000)


class DeletionOut(BaseModel):
    id: uuid.UUID
    patient_id: uuid.UUID
    scope: dict[str, Any]
    reason: str
    status: str
    requested_by: uuid.UUID
    approved_by: uuid.UUID | None
    executed_at: datetime | None
    legal_hold: bool
    rejection_reason: str | None
    certificate: dict[str, Any] | None
    created_at: datetime


def _out(r: DataDeletionRequest) -> DeletionOut:
    return DeletionOut(
        id=r.id,
        patient_id=r.patient_id,
        scope=r.scope,
        reason=r.reason,
        status=r.status,
        requested_by=r.requested_by,
        approved_by=r.approved_by,
        executed_at=r.executed_at,
        legal_hold=r.legal_hold,
        rejection_reason=r.rejection_reason,
        certificate=r.certificate,
        created_at=r.created_at,
    )


@router.post("/deletion-requests", response_model=DeletionOut, status_code=status.HTTP_201_CREATED)
async def request_deletion(
    data: DeletionIn, request: Request, user: OrgManager, session: TenantSession
) -> DeletionOut:
    if not any(data.scope.model_dump().values()):
        raise AppError("Choose what to delete.")
    p = await _patient(session, user.org_id, data.patient_id)
    r = DataDeletionRequest(
        organization_id=user.org_id,
        patient_id=p.id,
        scope=data.scope.model_dump(),
        reason=data.reason,
        requested_by=user.id,
        legal_hold=p.legal_hold,
    )
    session.add(r)
    await session.flush()
    await audit(
        session,
        action="privacy.deletion_requested",
        request=request,
        organization_id=user.org_id,
        actor_user_id=user.id,
        resource_type="data_deletion_request",
        resource_id=r.id,
        patient_id=p.id,
        metadata={"scope": sorted(k for k, v in data.scope.model_dump().items() if v)},
    )
    return _out(r)


@router.get("/deletion-requests", response_model=list[DeletionOut])
async def list_deletions(user: OrgManager, session: TenantSession) -> list[DeletionOut]:
    rows = (
        await session.execute(
            select(DataDeletionRequest)
            .where(DataDeletionRequest.organization_id == user.org_id)
            .order_by(DataDeletionRequest.created_at.desc())
            .limit(200)
        )
    ).scalars()
    return [_out(r) for r in rows]


async def _request(session: TenantSession, org_id: uuid.UUID, rid: uuid.UUID) -> DataDeletionRequest:
    r = (
        await session.execute(
            select(DataDeletionRequest)
            .where(DataDeletionRequest.organization_id == org_id, DataDeletionRequest.id == rid)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if r is None:
        raise NotFound("Request not found")
    if r.status != "requested":
        raise Conflict(f"This request is already {r.status}.")
    return r


@router.post("/deletion-requests/{rid}/approve", response_model=DeletionOut, dependencies=[StepUp])
async def approve_deletion(
    rid: uuid.UUID, request: Request, user: OrgManager, session: TenantSession
) -> DeletionOut:
    """A second administrator approves; the legal hold is checked at execution time; then it is executed."""
    r = await _request(session, user.org_id, rid)
    if r.requested_by == user.id:
        raise Forbidden("A different administrator must approve a deletion request.")
    p = await _patient(session, user.org_id, r.patient_id, include_deleted=True)
    if p.legal_hold:
        r.legal_hold = True
        await audit(
            session,
            action="privacy.deletion_blocked",
            request=request,
            organization_id=user.org_id,
            actor_user_id=user.id,
            resource_type="data_deletion_request",
            resource_id=r.id,
            patient_id=p.id,
            outcome="denied",
            metadata={"reason": "legal_hold"},
        )
        await session.commit()
        raise Conflict("The patient's record is under legal hold. Release the hold before deleting.")
    certificate = await service.execute_deletion(session, r, user.id)
    await audit(
        session,
        action="privacy.deletion_executed",
        request=request,
        organization_id=user.org_id,
        actor_user_id=user.id,
        resource_type="data_deletion_request",
        resource_id=r.id,
        patient_id=r.patient_id,
        metadata={
            "certificate_sha256": certificate["sha256"],
            "counts": certificate["counts"],
            "scope": certificate["scope"],
        },
    )
    return _out(r)


class DeletionRejectIn(Strict):
    reason: str = Field(min_length=5, max_length=500)


@router.post("/deletion-requests/{rid}/reject", response_model=DeletionOut)
async def reject_deletion(
    rid: uuid.UUID, data: DeletionRejectIn, request: Request, user: OrgManager, session: TenantSession
) -> DeletionOut:
    r = await _request(session, user.org_id, rid)
    r.status, r.rejection_reason = "rejected", data.reason
    await audit(
        session,
        action="privacy.deletion_rejected",
        request=request,
        organization_id=user.org_id,
        actor_user_id=user.id,
        resource_type="data_deletion_request",
        resource_id=r.id,
        patient_id=r.patient_id,
    )
    return _out(r)


class LegalHoldIn(Strict):
    on: bool
    reason: str | None = Field(default=None, max_length=300)


@router.put("/patients/{patient_id}/legal-hold", status_code=status.HTTP_204_NO_CONTENT)
async def set_legal_hold(
    patient_id: uuid.UUID, data: LegalHoldIn, request: Request, user: OrgManager, session: TenantSession
) -> Response:
    p = await _patient(session, user.org_id, patient_id)
    if data.on and not data.reason:
        raise AppError("Give the reason for the legal hold.")
    p.legal_hold, p.legal_hold_reason = data.on, data.reason if data.on else None
    await audit(
        session,
        action="privacy.legal_hold",
        request=request,
        organization_id=user.org_id,
        actor_user_id=user.id,
        resource_type="patient",
        resource_id=p.id,
        patient_id=p.id,
        metadata={"on": data.on},
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- DPDP: access and correction ----------------------------------------------------------------------


@router.get(
    "/patients/{patient_id}/export",
    response_class=Response,
    responses={200: {"content": {"application/zip": {}}}},
)
async def export(patient_id: uuid.UUID, request: Request, user: Writer, session: TenantSession) -> Response:
    """The patient's data package (access request). Hand it to the patient through a verified channel."""
    p = await _patient(session, user.org_id, patient_id)
    blob = await service.export_patient(session, user.org_id, p)
    await audit(
        session,
        action="privacy.export",
        request=request,
        organization_id=user.org_id,
        actor_user_id=user.id,
        resource_type="patient",
        resource_id=p.id,
        patient_id=p.id,
        metadata={"bytes": len(blob)},
    )
    return Response(
        content=blob,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="patient-data-{p.mrn}.zip"',
            "Cache-Control": "no-store",
        },
    )


class CorrectionIn(Strict):
    patient_id: uuid.UUID
    details: str = Field(min_length=5, max_length=4000)
    received_via: Literal["in_person", "phone", "email", "letter", "portal"] = "in_person"


class CorrectionResolve(Strict):
    outcome: Literal["corrected", "declined"]
    response: str = Field(min_length=5, max_length=4000)


class CorrectionOut(BaseModel):
    id: uuid.UUID
    patient_id: uuid.UUID
    details: str
    received_via: str
    status: str
    logged_by: uuid.UUID
    resolved_by: uuid.UUID | None
    resolved_at: datetime | None
    response: str | None
    created_at: datetime


def _cout(c: CorrectionRequest) -> CorrectionOut:
    return CorrectionOut(
        id=c.id,
        patient_id=c.patient_id,
        details=c.details,
        received_via=c.received_via,
        status=c.status,
        logged_by=c.logged_by,
        resolved_by=c.resolved_by,
        resolved_at=c.resolved_at,
        response=c.response,
        created_at=c.created_at,
    )


@router.post("/correction-requests", response_model=CorrectionOut, status_code=status.HTTP_201_CREATED)
async def log_correction(
    data: CorrectionIn, request: Request, user: Writer, session: TenantSession
) -> CorrectionOut:
    p = await _patient(session, user.org_id, data.patient_id)
    c = CorrectionRequest(
        organization_id=user.org_id,
        patient_id=p.id,
        details=data.details,
        received_via=data.received_via,
        logged_by=user.id,
    )
    session.add(c)
    await session.flush()
    await audit(
        session,
        action="privacy.correction_logged",
        request=request,
        organization_id=user.org_id,
        actor_user_id=user.id,
        resource_type="correction_request",
        resource_id=c.id,
        patient_id=p.id,
    )
    return _cout(c)


@router.get("/correction-requests", response_model=list[CorrectionOut])
async def list_corrections(
    user: Reader, session: TenantSession, patient_id: uuid.UUID | None = None
) -> list[CorrectionOut]:
    stmt = (
        select(CorrectionRequest)
        .where(CorrectionRequest.organization_id == user.org_id)
        .order_by(CorrectionRequest.created_at.desc())
        .limit(200)
    )
    if patient_id:
        stmt = stmt.where(CorrectionRequest.patient_id == patient_id)
    return [_cout(c) for c in (await session.execute(stmt)).scalars()]


@router.post("/correction-requests/{cid}/resolve", response_model=CorrectionOut)
async def resolve_correction(
    cid: uuid.UUID, data: CorrectionResolve, request: Request, user: Writer, session: TenantSession
) -> CorrectionOut:
    c = (
        await session.execute(
            select(CorrectionRequest).where(
                CorrectionRequest.organization_id == user.org_id, CorrectionRequest.id == cid
            )
        )
    ).scalar_one_or_none()
    if c is None:
        raise NotFound()
    if c.status != "open":
        raise Conflict("Already resolved.")
    c.status, c.response, c.resolved_by, c.resolved_at = data.outcome, data.response, user.id, utcnow()
    await audit(
        session,
        action="privacy.correction_resolved",
        request=request,
        organization_id=user.org_id,
        actor_user_id=user.id,
        resource_type="correction_request",
        resource_id=c.id,
        patient_id=c.patient_id,
        metadata={"outcome": data.outcome},
    )
    return _cout(c)


# --- settings: grievance contact, MFA policy, retention -----------------------------------------------


class GrievanceContact(Strict):
    name: str = Field(min_length=2, max_length=120)
    email: EmailStr
    phone: str | None = Field(default=None, max_length=30)


class PrivacySettings(Strict):
    grievance_contact: GrievanceContact | None = None
    require_mfa_for_approvers: bool = False
    audio_retention_days: int = Field(default=0, ge=0, le=3650)
    staged_records_retention_days: int = Field(default=90, ge=1, le=3650)


class RetentionReport(BaseModel):
    at: datetime
    counts: dict[str, Any]
    trigger: str


class PrivacySettingsOut(PrivacySettings):
    retention_reports: list[RetentionReport] = Field(default_factory=list)


async def _settings_out(session: TenantSession, org: Organization) -> PrivacySettingsOut:
    s = org.settings or {}
    reports = (
        await session.execute(
            select(AuditLog.created_at, AuditLog.metadata_)
            .where(AuditLog.organization_id == org.id, AuditLog.action == "retention.purge")
            .order_by(AuditLog.created_at.desc())
            .limit(10)
        )
    ).all()
    return PrivacySettingsOut(
        grievance_contact=s.get("grievance_contact"),
        require_mfa_for_approvers=bool(s.get("require_mfa_for_approvers", False)),
        audio_retention_days=org.audio_retention_days,
        staged_records_retention_days=int(s.get("staged_records_retention_days", 90)),
        retention_reports=[
            RetentionReport(
                at=at, counts=dict(m.get("counts", {})), trigger=str(m.get("trigger", "schedule"))
            )
            for at, m in reports
        ],
    )


@router.get("/settings", response_model=PrivacySettingsOut)
async def get_settings_(user: OrgManager, session: TenantSession) -> PrivacySettingsOut:
    org = await session.get(Organization, user.org_id)
    assert org is not None
    return await _settings_out(session, org)


@router.put("/settings", response_model=PrivacySettingsOut)
async def put_settings(
    data: PrivacySettings, request: Request, user: OrgManager, session: TenantSession
) -> PrivacySettingsOut:
    org = await session.get(Organization, user.org_id)
    assert org is not None
    org.settings = {
        **(org.settings or {}),
        "grievance_contact": data.grievance_contact.model_dump() if data.grievance_contact else None,
        "require_mfa_for_approvers": data.require_mfa_for_approvers,
        "staged_records_retention_days": data.staged_records_retention_days,
    }
    org.audio_retention_days = data.audio_retention_days
    await audit(
        session,
        action="privacy.settings_update",
        request=request,
        organization_id=user.org_id,
        actor_user_id=user.id,
        resource_type="organization",
        resource_id=org.id,
        metadata={
            "require_mfa_for_approvers": data.require_mfa_for_approvers,
            "audio_retention_days": data.audio_retention_days,
        },
    )
    return await _settings_out(session, org)


@router.post("/retention/run", response_model=RetentionReport)
async def run_retention(request: Request, user: OrgManager, session: TenantSession) -> RetentionReport:
    counts = await service.purge_retention(session, user.org_id)
    await audit(
        session,
        action="retention.purge",
        request=request,
        organization_id=user.org_id,
        actor_user_id=user.id,
        metadata={"counts": counts, "trigger": "manual"},
    )
    return RetentionReport(at=utcnow(), counts=counts, trigger="manual")
