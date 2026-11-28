"""Inpatient admissions: admission and discharge details (Phase 4, discharge summaries).

These fields are the only source of admission and discharge dates in a discharge summary: the AI never
writes a date, and a summary cannot be approved before the discharge is recorded here.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.core.db import utcnow
from app.core.deps import CurrentUser, TenantSession, require
from app.core.errors import AppError, Conflict, NotFound
from app.modules.audit.service import audit
from app.modules.billing.service import require_feature
from app.modules.consultations.models import Encounter
from app.modules.patients.models import Patient

router = APIRouter(prefix="/encounters", tags=["encounters"])
Reader = Annotated[CurrentUser, Depends(require("patient:read"))]
Writer = Annotated[CurrentUser, Depends(require("patient:write"))]


class AdmissionIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    patient_id: uuid.UUID
    admitted_at: datetime
    admission_reason: str | None = Field(default=None, max_length=2000)
    admission_diagnosis_text: str | None = Field(default=None, max_length=2000)
    ward_bed: str | None = Field(default=None, max_length=60)


class AdmissionUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    admitted_at: datetime | None = None
    admission_reason: str | None = Field(default=None, max_length=2000)
    admission_diagnosis_text: str | None = Field(default=None, max_length=2000)
    ward_bed: str | None = Field(default=None, max_length=60)


class DischargeIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    discharged_at: datetime
    discharge_condition: str = Field(min_length=2, max_length=500)


class EncounterOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    patient_id: uuid.UUID
    encounter_type: str
    status: str
    attending_user_id: uuid.UUID | None
    admitted_at: datetime | None
    discharged_at: datetime | None
    admission_reason: str | None
    admission_diagnosis_text: str | None
    ward_bed: str | None
    discharge_condition: str | None


async def _get(session: TenantSession, org_id: uuid.UUID, encounter_id: uuid.UUID) -> Encounter:
    enc = (
        await session.execute(
            select(Encounter).where(Encounter.organization_id == org_id, Encounter.id == encounter_id)
        )
    ).scalar_one_or_none()
    if enc is None:
        raise NotFound("Admission not found")
    return enc


async def _audit(
    session: TenantSession, request: Request, user: CurrentUser, action: str, enc: Encounter
) -> None:
    await audit(
        session,
        request=request,
        action=action,
        organization_id=user.org_id,
        actor_user_id=user.id,
        resource_type="encounter",
        resource_id=enc.id,
        patient_id=enc.patient_id,
    )


@router.post(
    "",
    response_model=EncounterOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_feature("discharge_summaries"))],
)
async def admit(data: AdmissionIn, request: Request, user: Writer, session: TenantSession) -> EncounterOut:
    patient = (
        await session.execute(
            select(Patient.id).where(Patient.organization_id == user.org_id, Patient.id == data.patient_id)
        )
    ).scalar_one_or_none()
    if patient is None:
        raise NotFound("Patient not found")
    if data.admitted_at > utcnow():
        raise AppError("The admission time cannot be in the future.")
    enc = Encounter(
        organization_id=user.org_id,
        patient_id=data.patient_id,
        encounter_type="inpatient",
        status="in_progress",
        attending_user_id=user.id,
        admitted_at=data.admitted_at,
        admission_reason=data.admission_reason,
        admission_diagnosis_text=data.admission_diagnosis_text,
        ward_bed=data.ward_bed,
    )
    session.add(enc)
    await session.flush()
    await _audit(session, request, user, "encounter.admit", enc)
    return EncounterOut.model_validate(enc)


@router.get("", response_model=list[EncounterOut])
async def list_admissions(
    user: Reader, session: TenantSession, patient_id: uuid.UUID | None = None
) -> list[EncounterOut]:
    stmt = select(Encounter).where(
        Encounter.organization_id == user.org_id, Encounter.encounter_type == "inpatient"
    )
    if patient_id:
        stmt = stmt.where(Encounter.patient_id == patient_id)
    rows = (await session.execute(stmt.order_by(Encounter.admitted_at.desc()).limit(200))).scalars()
    return [EncounterOut.model_validate(e) for e in rows]


@router.get("/{encounter_id}", response_model=EncounterOut)
async def get(
    encounter_id: uuid.UUID, request: Request, user: Reader, session: TenantSession
) -> EncounterOut:
    enc = await _get(session, user.org_id, encounter_id)
    await _audit(session, request, user, "encounter.read", enc)
    return EncounterOut.model_validate(enc)


@router.patch("/{encounter_id}", response_model=EncounterOut)
async def update_admission(
    encounter_id: uuid.UUID, data: AdmissionUpdate, request: Request, user: Writer, session: TenantSession
) -> EncounterOut:
    enc = await _get(session, user.org_id, encounter_id)
    if enc.status == "finished":
        raise Conflict("The patient has been discharged; admission details can no longer change.")
    for key, value in data.model_dump(exclude_unset=True).items():
        setattr(enc, key, value)
    await _audit(session, request, user, "encounter.update", enc)
    return EncounterOut.model_validate(enc)


@router.post("/{encounter_id}/discharge", response_model=EncounterOut)
async def discharge(
    encounter_id: uuid.UUID, data: DischargeIn, request: Request, user: Writer, session: TenantSession
) -> EncounterOut:
    """Record the discharge time and condition. These are the summary's discharge details."""
    enc = await _get(session, user.org_id, encounter_id)
    if enc.encounter_type != "inpatient":
        raise AppError("Only inpatient admissions are discharged.")
    if enc.admitted_at and data.discharged_at < enc.admitted_at:
        raise AppError("The discharge time is before the admission time.")
    if data.discharged_at > utcnow():
        raise AppError("The discharge time cannot be in the future.")
    enc.discharged_at, enc.discharge_condition, enc.status = (
        data.discharged_at,
        data.discharge_condition,
        "finished",
    )
    await _audit(session, request, user, "encounter.discharge", enc)
    return EncounterOut.model_validate(enc)
