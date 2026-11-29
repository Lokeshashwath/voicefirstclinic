from __future__ import annotations

import uuid
from datetime import UTC, datetime, time
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request, status
from pydantic import BaseModel

from app.core.db import set_tenant
from app.core.deps import CurrentUser, TenantSession, require
from app.jobs.dispatch import enqueue
from app.modules.audit.service import audit
from app.modules.billing import service as billing
from app.modules.consultations import service
from app.modules.consultations.models import Consultation
from app.modules.consultations.schemas import ConsentIn, ConsultationCreate, ConsultationOut, StopRequest
from app.modules.scribe import service as scribe
from app.modules.users.departments import member_of

router = APIRouter(prefix="/consultations", tags=["consultations"])
Conductor = Annotated[CurrentUser, Depends(require("consultation:conduct"))]
Reader = Annotated[CurrentUser, Depends(require("patient:read"))]


class StopResult(BaseModel):
    consultation: ConsultationOut
    note_id: uuid.UUID | None


@router.post("", response_model=ConsultationOut, status_code=status.HTTP_201_CREATED)
async def create(
    data: ConsultationCreate, request: Request, user: Conductor, session: TenantSession
) -> ConsultationOut:
    c = await service.create(session, user.org_id, user.id, data)
    await audit(
        session,
        request=request,
        action="consultation.create",
        organization_id=user.org_id,
        actor_user_id=user.id,
        resource_type="consultation",
        resource_id=c.id,
        patient_id=c.patient_id,
    )
    return await service.to_out(session, c, detail=True)


@router.get("", response_model=list[ConsultationOut])
async def list_consultations(
    user: Reader,
    session: TenantSession,
    patient_id: uuid.UUID | None = None,
    status_filter: Annotated[
        Literal["scheduled", "in_progress", "paused", "completed", "cancelled"] | None, Query(alias="status")
    ] = None,
    today: bool = False,
    department_id: uuid.UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[ConsultationOut]:
    stmt = service.ConsultationRepository(session, user.org_id).query()
    if department_id:
        stmt = stmt.where(member_of(Consultation.doctor_user_id, department_id))
    if patient_id:
        stmt = stmt.where(Consultation.patient_id == patient_id)
    if status_filter:
        stmt = stmt.where(Consultation.status == status_filter)
    if today:
        stmt = stmt.where(
            Consultation.created_at >= datetime.combine(datetime.now(UTC).date(), time.min, UTC)
        )
    rows = (await session.execute(stmt.order_by(Consultation.created_at.desc()).limit(limit))).scalars().all()
    out = []
    for c in rows:
        item = await service.to_out(session, c)
        item.patient = await service.patient_brief(session, user.org_id, c.patient_id)
        out.append(item)
    return out


@router.get("/{consultation_id}", response_model=ConsultationOut)
async def get(
    consultation_id: uuid.UUID, request: Request, user: Reader, session: TenantSession
) -> ConsultationOut:
    c = await service.get(session, user.org_id, consultation_id)
    await audit(
        session,
        request=request,
        action="consultation.read",
        organization_id=user.org_id,
        actor_user_id=user.id,
        resource_type="consultation",
        resource_id=c.id,
        patient_id=c.patient_id,
    )
    return await service.to_out(session, c, detail=True)


@router.post("/{consultation_id}/consent", response_model=ConsultationOut)
async def consent(
    consultation_id: uuid.UUID, data: ConsentIn, request: Request, user: Conductor, session: TenantSession
) -> ConsultationOut:
    c = await service.get(session, user.org_id, consultation_id)
    await service.record_consent(
        session,
        c,
        user.id,
        granted=data.granted,
        method=data.method,
        language=data.language_presented,
        witness=data.witness_name,
    )
    await audit(
        session,
        request=request,
        action="consent.record",
        organization_id=user.org_id,
        actor_user_id=user.id,
        resource_type="consultation",
        resource_id=c.id,
        patient_id=c.patient_id,
        metadata={"purposes": list(service.CAPTURE_CONSENT), "granted": data.granted, "method": data.method},
    )
    return await service.to_out(session, c, detail=True)


async def _transition(
    consultation_id: uuid.UUID,
    action: Literal["start", "pause", "resume"],
    request: Request,
    user: CurrentUser,
    session: TenantSession,
) -> ConsultationOut:
    c = await service.get(session, user.org_id, consultation_id, for_update=True)
    await service.transition(session, c, action)
    await audit(
        session,
        request=request,
        action=f"consultation.{action}",
        organization_id=user.org_id,
        actor_user_id=user.id,
        resource_type="consultation",
        resource_id=c.id,
        patient_id=c.patient_id,
    )
    return await service.to_out(session, c, detail=True)


@router.post("/{consultation_id}/start", response_model=ConsultationOut)
async def start(
    consultation_id: uuid.UUID, request: Request, user: Conductor, session: TenantSession
) -> ConsultationOut:
    return await _transition(consultation_id, "start", request, user, session)


@router.post("/{consultation_id}/pause", response_model=ConsultationOut)
async def pause(
    consultation_id: uuid.UUID, request: Request, user: Conductor, session: TenantSession
) -> ConsultationOut:
    return await _transition(consultation_id, "pause", request, user, session)


@router.post("/{consultation_id}/resume", response_model=ConsultationOut)
async def resume(
    consultation_id: uuid.UUID, request: Request, user: Conductor, session: TenantSession
) -> ConsultationOut:
    return await _transition(consultation_id, "resume", request, user, session)


@router.post("/{consultation_id}/stop", response_model=StopResult)
async def stop(
    consultation_id: uuid.UUID,
    request: Request,
    user: Conductor,
    session: TenantSession,
    data: StopRequest | None = None,
) -> StopResult:
    c = await service.get(session, user.org_id, consultation_id, for_update=True)
    await service.transition(session, c, "stop")
    await audit(
        session,
        request=request,
        action="consultation.stop",
        organization_id=user.org_id,
        actor_user_id=user.id,
        resource_type="consultation",
        resource_id=c.id,
        patient_id=c.patient_id,
    )
    note_id = None
    if (data or StopRequest()).generate_note and user.has("note:edit"):
        note = await scribe.start_generation(session, c, user.id)
        note_id = note.id
        await audit(
            session,
            request=request,
            action="note.generate",
            organization_id=user.org_id,
            actor_user_id=user.id,
            resource_type="clinical_note",
            resource_id=note.id,
            patient_id=c.patient_id,
        )
    stop_data = data or StopRequest()
    if (
        stop_data.draft_prescription
        and user.has("rx:draft")
        and await billing.can(session, user.org_id, "prescriptions")
    ):
        await session.commit()  # the job runs in its own transaction and must see the stopped consultation
        await set_tenant(session, user.org_id)
        await enqueue(
            "prescription.from_consultation",
            {"org_id": str(user.org_id), "consultation_id": str(c.id), "user_id": str(user.id)},
        )
    return StopResult(consultation=await service.to_out(session, c, detail=True), note_id=note_id)
