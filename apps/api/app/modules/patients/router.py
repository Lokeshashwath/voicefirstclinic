import uuid
from datetime import date
from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, Query, Request, Response, status
from pydantic import BaseModel
from sqlalchemy import select

from app.core.db import utcnow
from app.core.deps import CurrentUser, TenantSession, require
from app.core.errors import NotFound
from app.modules.audit.models import AuditLog
from app.modules.audit.service import audit
from app.modules.auth.mfa import StepUp
from app.modules.patients import merge as merging
from app.modules.patients import service
from app.modules.patients.models import Patient, PatientAllergy, PatientCondition, PatientMedication
from app.modules.patients.schemas import (
    AccessHistoryEntry,
    AllergyIn,
    AllergyOut,
    ConditionIn,
    ConditionOut,
    DuplicateCheckRequest,
    DuplicateCheckResult,
    MedicationIn,
    MedicationOut,
    MergeIn,
    MergeOut,
    PatientCreate,
    PatientOut,
    PatientPage,
    PatientUpdate,
    TimelineEvent,
)
from app.modules.users.models import User

router = APIRouter(prefix="/patients", tags=["patients"])

Reader = Annotated[CurrentUser, Depends(require("patient:read"))]
Writer = Annotated[CurrentUser, Depends(require("patient:write"))]
Auditor = Annotated[CurrentUser, Depends(require("audit:read"))]
Merger = Annotated[CurrentUser, Depends(require("patient:merge", "patient:write"))]


async def _get_patient(
    session: TenantSession, user: CurrentUser, patient_id: uuid.UUID, *, for_update: bool = False
) -> Patient:
    patient = await service.PatientRepository(session, user.org_id).get(patient_id, for_update=for_update)
    if patient is None:
        kept = await merging.merged_target(session, user.org_id, patient_id)
        if kept is not None:
            raise merging.PatientMerged(
                "This record was merged into another patient. Open that record instead.",
                extra={"merged_into_patient_id": str(kept)},
            )
        raise NotFound("Patient not found")
    return patient


@router.post("/{patient_id}/merge", response_model=MergeOut, dependencies=[StepUp])
async def merge_patient(
    patient_id: uuid.UUID, data: MergeIn, request: Request, user: Merger, session: TenantSession
) -> MergeOut:
    """Fold a duplicate record into this one. Everything moves; the duplicate stays, marked as merged."""
    result = await merging.merge(session, user.org_id, patient_id, data.duplicate_patient_id, user.id)
    for pid, role in ((patient_id, "kept"), (data.duplicate_patient_id, "merged_away")):
        await audit(
            session,
            request=request,
            action="patient.merge",
            organization_id=user.org_id,
            actor_user_id=user.id,
            resource_type="patient",
            resource_id=pid,
            patient_id=pid,
            metadata={
                "role": role,
                "kept_patient_id": str(patient_id),
                "merged_patient_id": str(data.duplicate_patient_id),
                "moved": result.moved,
                "reason": data.reason,
            },
        )
    return MergeOut(patient=await service.to_out(session, result.kept), moved=result.moved)


@router.get("", response_model=PatientPage)
async def list_patients(
    request: Request,
    user: Reader,
    session: TenantSession,
    q: Annotated[str | None, Query(max_length=100, description="Name, MRN (e.g. P000123) or phone")] = None,
    dob: date | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> PatientPage:
    page, kind = await service.search_patients(session, user.org_id, q, dob, limit, cursor)
    await audit(
        session,
        request=request,
        action="patient.search",
        organization_id=user.org_id,
        actor_user_id=user.id,
        metadata={"query_type": kind, "results": len(page.items)},
    )
    return page


@router.post("/duplicates/check", response_model=DuplicateCheckResult)
async def check_duplicates(
    data: DuplicateCheckRequest, user: Writer, session: TenantSession
) -> DuplicateCheckResult:
    return await service.find_duplicates(session, user.org_id, data)


@router.post("", response_model=PatientOut, status_code=status.HTTP_201_CREATED)
async def create_patient(
    data: PatientCreate,
    request: Request,
    user: Writer,
    session: TenantSession,
    confirm_not_duplicate: bool = False,
) -> PatientOut:
    patient, dup = await service.create_patient(
        session, user.org_id, user.id, data, confirm_not_duplicate=confirm_not_duplicate
    )
    await audit(
        session,
        request=request,
        action="patient.create",
        organization_id=user.org_id,
        actor_user_id=user.id,
        resource_type="patient",
        resource_id=patient.id,
        patient_id=patient.id,
    )
    if dup.is_likely_duplicate:
        await audit(
            session,
            request=request,
            action="patient.duplicate_override",
            organization_id=user.org_id,
            actor_user_id=user.id,
            resource_type="patient",
            resource_id=patient.id,
            patient_id=patient.id,
            metadata={"candidate_ids": [str(c.id) for c in dup.candidates]},
        )
    return await service.to_out(session, patient)


@router.get("/{patient_id}", response_model=PatientOut)
async def get_patient(
    patient_id: uuid.UUID, request: Request, user: Reader, session: TenantSession
) -> PatientOut:
    patient = await _get_patient(session, user, patient_id)
    await audit(
        session,
        request=request,
        action="patient.read",
        organization_id=user.org_id,
        actor_user_id=user.id,
        resource_type="patient",
        resource_id=patient.id,
        patient_id=patient.id,
    )
    return await service.to_out(session, patient)


@router.put("/{patient_id}", response_model=PatientOut)
async def update_patient(
    patient_id: uuid.UUID, data: PatientUpdate, request: Request, user: Writer, session: TenantSession
) -> PatientOut:
    patient = await _get_patient(session, user, patient_id, for_update=True)
    fields = await service.update_patient(session, patient, user.id, data)
    await audit(
        session,
        request=request,
        action="patient.update",
        organization_id=user.org_id,
        actor_user_id=user.id,
        resource_type="patient",
        resource_id=patient.id,
        patient_id=patient.id,
        metadata={"fields": fields},
    )
    await session.refresh(patient)
    return await service.to_out(session, patient)


@router.get("/{patient_id}/timeline", response_model=list[TimelineEvent])
async def get_timeline(
    patient_id: uuid.UUID, request: Request, user: Reader, session: TenantSession
) -> list[TimelineEvent]:
    patient = await _get_patient(session, user, patient_id)
    await audit(
        session,
        request=request,
        action="patient.timeline.read",
        organization_id=user.org_id,
        actor_user_id=user.id,
        resource_type="patient",
        resource_id=patient.id,
        patient_id=patient.id,
    )
    return await service.timeline(session, user.org_id, patient)


@router.get("/{patient_id}/access-history", response_model=list[AccessHistoryEntry])
async def access_history(
    patient_id: uuid.UUID, request: Request, user: Auditor, session: TenantSession
) -> list[AccessHistoryEntry]:
    patient = await _get_patient(session, user, patient_id)
    rows = (
        await session.execute(
            select(
                AuditLog.created_at, AuditLog.action, AuditLog.outcome, AuditLog.actor_user_id, User.full_name
            )
            .outerjoin(User, User.id == AuditLog.actor_user_id)
            .where(AuditLog.organization_id == user.org_id, AuditLog.patient_id == patient.id)
            .order_by(AuditLog.created_at.desc())
            .limit(200)
        )
    ).all()
    await audit(
        session,
        request=request,
        action="patient.access_history.read",
        organization_id=user.org_id,
        actor_user_id=user.id,
        resource_type="patient",
        resource_id=patient.id,
        patient_id=patient.id,
    )
    return [
        AccessHistoryEntry(at=r[0], action=r[1], outcome=r[2], actor_user_id=r[3], actor_name=r[4])
        for r in rows
    ]


# --- clinical fact sub-resources (allergies, conditions, medications) ---------------------------


def _fact_routes(
    path: str, model: Any, in_schema: type[BaseModel], out_schema: type[BaseModel], label: str
) -> None:
    async def list_items(patient_id: uuid.UUID, user: Reader, session: TenantSession) -> list[Any]:
        await _get_patient(session, user, patient_id)
        rows = (
            (
                await session.execute(
                    select(model)
                    .where(
                        model.organization_id == user.org_id,
                        model.patient_id == patient_id,
                        model.deleted_at.is_(None),
                    )
                    .order_by(model.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        return [out_schema.model_validate(r) for r in rows]

    async def create_item(
        patient_id: uuid.UUID,
        data: in_schema,  # type: ignore[valid-type]
        request: Request,
        user: Writer,
        session: TenantSession,
    ) -> Any:
        patient = await _get_patient(session, user, patient_id)
        item = model(
            organization_id=user.org_id,
            patient_id=patient.id,
            recorded_by=user.id,
            **cast(BaseModel, data).model_dump(),
        )
        session.add(item)
        await session.flush()
        await session.refresh(item)
        await audit(
            session,
            request=request,
            action=f"patient.{label}.create",
            organization_id=user.org_id,
            actor_user_id=user.id,
            resource_type=model.__tablename__,
            resource_id=item.id,
            patient_id=patient.id,
        )
        return out_schema.model_validate(item)

    async def _get_item(
        session: TenantSession, user: CurrentUser, patient_id: uuid.UUID, item_id: uuid.UUID
    ) -> Any:
        item = (
            await session.execute(
                select(model)
                .where(
                    model.organization_id == user.org_id,
                    model.patient_id == patient_id,
                    model.id == item_id,
                    model.deleted_at.is_(None),
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if item is None:
            raise NotFound()
        return item

    async def update_item(
        patient_id: uuid.UUID,
        item_id: uuid.UUID,
        data: in_schema,  # type: ignore[valid-type]
        request: Request,
        user: Writer,
        session: TenantSession,
    ) -> Any:
        item = await _get_item(session, user, patient_id, item_id)
        for field, value in cast(BaseModel, data).model_dump().items():
            setattr(item, field, value)
        item.recorded_by = user.id
        await session.flush()
        await session.refresh(item)
        await audit(
            session,
            request=request,
            action=f"patient.{label}.update",
            organization_id=user.org_id,
            actor_user_id=user.id,
            resource_type=model.__tablename__,
            resource_id=item.id,
            patient_id=patient_id,
        )
        return out_schema.model_validate(item)

    async def delete_item(
        patient_id: uuid.UUID, item_id: uuid.UUID, request: Request, user: Writer, session: TenantSession
    ) -> Response:
        item = await _get_item(session, user, patient_id, item_id)
        item.deleted_at = utcnow()
        await audit(
            session,
            request=request,
            action=f"patient.{label}.delete",
            organization_id=user.org_id,
            actor_user_id=user.id,
            resource_type=model.__tablename__,
            resource_id=item.id,
            patient_id=patient_id,
        )
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    router.add_api_route(
        f"/{{patient_id}}/{path}",
        list_items,
        methods=["GET"],
        response_model=list[out_schema],  # type: ignore[valid-type]
        name=f"list_{label}",
        summary=f"List {path}",
    )
    router.add_api_route(
        f"/{{patient_id}}/{path}",
        create_item,
        methods=["POST"],
        response_model=out_schema,
        status_code=201,
        name=f"create_{label}",
        summary=f"Add {label}",
    )
    router.add_api_route(
        f"/{{patient_id}}/{path}/{{item_id}}",
        update_item,
        methods=["PUT"],
        response_model=out_schema,
        name=f"update_{label}",
        summary=f"Update {label}",
    )
    router.add_api_route(
        f"/{{patient_id}}/{path}/{{item_id}}",
        delete_item,
        methods=["DELETE"],
        status_code=204,
        name=f"delete_{label}",
        summary=f"Remove {label} (soft delete)",
    )


_fact_routes("allergies", PatientAllergy, AllergyIn, AllergyOut, "allergy")
_fact_routes("conditions", PatientCondition, ConditionIn, ConditionOut, "condition")
_fact_routes("medications", PatientMedication, MedicationIn, MedicationOut, "medication")
