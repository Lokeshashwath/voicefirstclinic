"""EHR integration API. Thin: validate, authorize, call the service, audit, return."""

from __future__ import annotations

import json
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.db import get_session, set_tenant
from app.core.deps import CurrentUser, TenantSession, require
from app.core.errors import AppError, Conflict, NotFound, Unauthorized
from app.integrations import outbox, service, smart, staging
from app.integrations.auth import CREDENTIAL_MODELS, HmacCredentials
from app.integrations.canonical import Identifier, PatientQuery
from app.integrations.connectors.base import ConnectorError, registered_types
from app.integrations.connectors.webhook import verify
from app.integrations.contexts import context_for, load_mappings
from app.integrations.mapping import TRANSFORMS, Rule, apply
from app.integrations.models import EhrConnection
from app.integrations.schemas import (
    ConnectionCreate,
    ConnectionOut,
    ConnectionUpdate,
    DryRunIn,
    DryRunOut,
    EhrPatientOut,
    EhrPatientSearch,
    JobDetail,
    JobOut,
    LinkOut,
    LinkRequest,
    MappingOut,
    MappingSet,
    RejectRecords,
    StagedRecordOut,
    StageOut,
    StageRequest,
    SyncRequest,
    SyncStatusOut,
    TestOut,
)
from app.modules.audit.service import audit
from app.modules.billing import service as billing
from app.modules.billing.service import require_feature

router = APIRouter(prefix="/integrations", tags=["integrations"])
webhooks = APIRouter(prefix="/webhooks", tags=["integrations"])
Manager = Annotated[CurrentUser, Depends(require("integration:manage"))]
Syncer = Annotated[CurrentUser, Depends(require("sync:approve"))]
Reader = Annotated[CurrentUser, Depends(require("patient:read"))]
Importer = Annotated[CurrentUser, Depends(require("patient:write"))]


class ConnectorTypesOut(BaseModel):
    connector_types: list[str]
    auth_types: list[str]
    transforms: list[str]


class SummaryOut(BaseModel):
    operating_mode: str
    integrated: bool
    connections: int
    active: int
    queued: int
    failed: int
    action_needed: int
    staged_patients: int


async def _audit(
    session: AsyncSession,
    request: Request,
    user: CurrentUser,
    action: str,
    resource_id: uuid.UUID | None,
    resource_type: str = "ehr_connection",
    patient_id: uuid.UUID | None = None,
    metadata: dict[str, Any] | None = None,
) -> None:
    await audit(
        session,
        action=action,
        request=request,
        organization_id=user.org_id,
        actor_user_id=user.id,
        resource_type=resource_type,
        resource_id=resource_id,
        patient_id=patient_id,
        metadata=metadata,
    )


async def _require_integrated(session: AsyncSession, org_id: uuid.UUID) -> None:
    if not await service.is_integrated(session, org_id):
        raise Conflict(
            "This organization runs in standalone mode. Switch to integrated or hybrid mode in Settings "
            "to use EHR integrations."
        )


@router.get("/connector-types", response_model=ConnectorTypesOut)
async def connector_types(user: Manager) -> ConnectorTypesOut:
    del user
    return ConnectorTypesOut(
        connector_types=registered_types(),
        auth_types=sorted(CREDENTIAL_MODELS),
        transforms=sorted(TRANSFORMS),
    )


@router.get("/summary", response_model=SummaryOut)
async def summary(user: Reader, session: TenantSession) -> SummaryOut:
    from app.modules.organizations.models import Organization

    org = await session.get(Organization, user.org_id)
    conns = await service.list_connections(session, user.org_id)
    return SummaryOut(
        operating_mode=org.operating_mode if org else "standalone",
        integrated=bool(org and org.operating_mode in outbox.INTEGRATED_MODES),
        connections=len(conns),
        active=sum(c.status == "active" for c in conns),
        queued=sum(c.counts.queued for c in conns),
        failed=sum(c.counts.failed for c in conns),
        action_needed=sum(c.counts.action_needed for c in conns),
        staged_patients=await staging.staged_count(session, user.org_id),
    )


class SourceOut(BaseModel):
    id: uuid.UUID
    name: str
    connector_type: str


@router.get("/sources", response_model=list[SourceOut])
async def inbound_sources(user: Reader, session: TenantSession) -> list[SourceOut]:
    """Active connections that can import patients (for patient search in hybrid/integrated mode)."""
    if not await service.is_integrated(session, user.org_id):
        return []
    return [
        SourceOut(id=c.id, name=c.name, connector_type=c.connector_type)
        for c in await service.list_connections(session, user.org_id)
        if c.status == "active" and c.capabilities.inbound_patients
    ]


@router.get("/connections", response_model=list[ConnectionOut])
async def list_connections(user: Manager, session: TenantSession) -> list[ConnectionOut]:
    return await service.list_connections(session, user.org_id)


def _public_base() -> str:
    return get_settings().app_base_url.rstrip("/")


@router.post(
    "/connections",
    response_model=ConnectionOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_feature("ehr_integration"))],
)
async def create_connection(
    data: ConnectionCreate, request: Request, user: Manager, session: TenantSession
) -> ConnectionOut:
    await _require_integrated(session, user.org_id)
    await billing.ensure_limit(session, user.org_id, "ehr_connections", adding=1)
    conn = await service.create_connection(session, user.org_id, user.id, data)
    await _audit(
        session,
        request,
        user,
        "integration.connection_create",
        conn.id,
        metadata={"type": conn.connector_type, "auth": conn.auth_type},
    )
    return service.to_out(conn, public_base=_public_base())


@router.get("/connections/{connection_id}", response_model=ConnectionOut)
async def get_connection(connection_id: uuid.UUID, user: Manager, session: TenantSession) -> ConnectionOut:
    conn = await service.get_connection(session, user.org_id, connection_id)
    counts = await service._counts(session, user.org_id)
    return service.to_out(conn, counts.get(conn.id), public_base=_public_base())


@router.patch("/connections/{connection_id}", response_model=ConnectionOut)
async def update_connection(
    connection_id: uuid.UUID, data: ConnectionUpdate, request: Request, user: Manager, session: TenantSession
) -> ConnectionOut:
    conn = await service.get_connection(session, user.org_id, connection_id)
    await service.update_connection(session, conn, data)
    await _audit(
        session,
        request,
        user,
        "integration.connection_update",
        conn.id,
        metadata={
            "fields": sorted(k for k, v in data.model_dump(exclude_unset=True).items() if v is not None)
        },
    )
    return service.to_out(conn, public_base=_public_base())


@router.post(
    "/connections/{connection_id}/test",
    response_model=TestOut,
    dependencies=[Depends(require_feature("ehr_integration"))],
)
async def test_connection(
    connection_id: uuid.UUID, request: Request, user: Manager, session: TenantSession
) -> TestOut:
    conn = await service.get_connection(session, user.org_id, connection_id)
    result, caps = await service.test_connection(session, conn)
    await _audit(session, request, user, "integration.connection_test", conn.id, metadata={"ok": result.ok})
    return TestOut(
        result=result, capabilities=caps, connection=service.to_out(conn, public_base=_public_base())
    )


@router.post("/connections/{connection_id}/pause", response_model=ConnectionOut)
async def pause(
    connection_id: uuid.UUID, request: Request, user: Manager, session: TenantSession
) -> ConnectionOut:
    conn = await service.set_paused(
        session, await service.get_connection(session, user.org_id, connection_id), True
    )
    await _audit(session, request, user, "integration.connection_pause", conn.id)
    return service.to_out(conn, public_base=_public_base())


@router.post("/connections/{connection_id}/resume", response_model=ConnectionOut)
async def resume(
    connection_id: uuid.UUID, request: Request, user: Manager, session: TenantSession
) -> ConnectionOut:
    conn = await service.set_paused(
        session, await service.get_connection(session, user.org_id, connection_id), False
    )
    await _audit(session, request, user, "integration.connection_resume", conn.id)
    return service.to_out(conn, public_base=_public_base())


@router.get("/connections/{connection_id}/mappings", response_model=list[MappingOut])
async def get_mappings(connection_id: uuid.UUID, user: Manager, session: TenantSession) -> list[MappingOut]:
    return await service.list_mappings(
        session, await service.get_connection(session, user.org_id, connection_id)
    )


@router.put("/connections/{connection_id}/mappings", response_model=list[MappingOut])
async def put_mappings(
    connection_id: uuid.UUID, data: MappingSet, request: Request, user: Manager, session: TenantSession
) -> list[MappingOut]:
    conn = await service.get_connection(session, user.org_id, connection_id)
    out = await service.replace_mappings(session, conn, data.mappings)
    await _audit(session, request, user, "integration.mappings_update", conn.id, metadata={"count": len(out)})
    return out


@router.post("/connections/{connection_id}/mappings/dry-run", response_model=DryRunOut)
async def dry_run(
    connection_id: uuid.UUID, data: DryRunIn, user: Manager, session: TenantSession
) -> DryRunOut:
    return await service.dry_run(
        session, await service.get_connection(session, user.org_id, connection_id), data
    )


@router.post(
    "/connections/{connection_id}/sync",
    response_model=JobOut,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_feature("ehr_integration"))],
)
async def manual_sync(
    connection_id: uuid.UUID, data: SyncRequest, request: Request, user: Syncer, session: TenantSession
) -> JobOut:
    await _require_integrated(session, user.org_id)
    conn = await service.get_connection(session, user.org_id, connection_id)
    job_id = await outbox.enqueue_manual(
        session, user.org_id, conn, data.resource_type, data.resource_id, user.id
    )
    job, name = await service.get_job(session, user.org_id, job_id)
    await _audit(
        session,
        request,
        user,
        "sync.requested",
        data.resource_id,
        resource_type=data.resource_type,
        metadata={"job_id": str(job_id), "connection_id": str(conn.id)},
    )
    return service.job_out(job, name)


@router.get("/jobs", response_model=list[JobOut])
async def list_jobs(
    user: Manager,
    session: TenantSession,
    connection_id: uuid.UUID | None = None,
    status_filter: Annotated[str | None, Query(alias="status", pattern=r"^[a-z_]+$")] = None,
    resource_type: str | None = None,
    resource_id: uuid.UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[JobOut]:
    return await service.list_jobs(
        session,
        user.org_id,
        connection_id=connection_id,
        status=status_filter,
        resource_type=resource_type,
        resource_id=resource_id,
        limit=limit,
    )


@router.get("/jobs/{job_id}", response_model=JobDetail)
async def job_detail(job_id: uuid.UUID, user: Manager, session: TenantSession) -> JobDetail:
    return await service.job_detail(session, user.org_id, job_id)


@router.post("/jobs/{job_id}/retry", response_model=JobOut)
async def retry_job(job_id: uuid.UUID, request: Request, user: Syncer, session: TenantSession) -> JobOut:
    out = await service.retry_job(session, user.org_id, job_id)
    await _audit(session, request, user, "sync.retry", job_id, resource_type="synchronization_job")
    return out


@router.post("/jobs/{job_id}/cancel", response_model=JobOut)
async def cancel_job(job_id: uuid.UUID, request: Request, user: Syncer, session: TenantSession) -> JobOut:
    out = await service.cancel_job(session, user.org_id, job_id)
    await _audit(session, request, user, "sync.cancel", job_id, resource_type="synchronization_job")
    return out


@router.get("/sync-status", response_model=SyncStatusOut)
async def sync_status(
    resource_type: Annotated[str, Query(pattern=r"^(clinical_note|prescription|discharge_summary)$")],
    resource_id: uuid.UUID,
    user: Reader,
    session: TenantSession,
) -> SyncStatusOut:
    jobs = await service.list_jobs(
        session, user.org_id, resource_type=resource_type, resource_id=resource_id, limit=20
    )
    return SyncStatusOut(
        resource_type=resource_type,
        resource_id=resource_id,
        jobs=jobs,
        integrated=await service.is_integrated(session, user.org_id),
    )


# --- SMART App Launch ----------------------------------------------------------------------------------


class AuthorizeIn(BaseModel):
    iss: str = Field(min_length=8, max_length=500)
    launch: str | None = Field(default=None, max_length=500)


class CallbackIn(BaseModel):
    code: str = Field(min_length=1, max_length=2000)
    state: str = Field(min_length=16, max_length=200)


@router.post(
    "/smart/authorize",
    response_model=smart.AuthorizeOut,
    dependencies=[Depends(require_feature("ehr_integration"))],
)
async def smart_authorize(
    data: AuthorizeIn, request: Request, user: Reader, session: TenantSession
) -> smart.AuthorizeOut:
    out = await smart.authorize(session, user.org_id, user.id, data.iss, data.launch)
    await _audit(
        session,
        request,
        user,
        "integration.smart_authorize",
        out.connection_id,
        metadata={"ehr_launch": bool(data.launch)},
    )
    return out


@router.post("/smart/callback", response_model=smart.LaunchContext)
async def smart_callback(
    data: CallbackIn, request: Request, user: Reader, session: TenantSession
) -> smart.LaunchContext:
    out = await smart.callback(session, user.org_id, user.id, data.code, data.state)
    await _audit(
        session,
        request,
        user,
        "integration.smart_launch",
        out.connection_id,
        patient_id=out.patient_id,
        metadata={"linked": out.patient_id is not None, "staged": out.staged_record_id is not None},
    )
    return out


# --- inbound: search, stage, review -------------------------------------------------------------------


@router.post(
    "/connections/{connection_id}/patients/search",
    response_model=list[EhrPatientOut],
    dependencies=[Depends(require_feature("ehr_integration"))],
)
async def search_ehr_patients(
    connection_id: uuid.UUID, data: EhrPatientSearch, request: Request, user: Reader, session: TenantSession
) -> list[EhrPatientOut]:
    await _require_integrated(session, user.org_id)
    conn = await service.get_connection(session, user.org_id, connection_id)
    ident = (
        Identifier(system=data.identifier_system or "", value=data.identifier_value)
        if data.identifier_value and data.identifier_system
        else None
    )
    query = PatientQuery(
        identifier=ident, given_name=data.given_name, family_name=data.family_name, birth_date=data.birth_date
    )
    out = await staging.search_ehr(session, conn, query)
    await _audit(
        session, request, user, "integration.patient_search", conn.id, metadata={"results": len(out)}
    )
    return out


async def _stage_out(
    session: AsyncSession, org_id: uuid.UUID, patient_record_id: uuid.UUID, rejected: int = 0
) -> StageOut:
    prec, facts = await staging.records_for_patient(session, org_id, patient_record_id)
    conn = await session.get(EhrConnection, prec.connection_id)
    name = conn.name if conn else ""
    p_out = staging.record_out(prec, name)
    matches: list[Any] = []
    if prec.status == "staged" and prec.patient_id is None:
        from app.integrations.canonical import CanonicalPatient

        try:
            matches = await staging.local_matches(
                session, org_id, CanonicalPatient.model_validate(p_out.payload)
            )
        except ValueError:
            matches = []
    return StageOut(
        patient_record=p_out,
        records=[staging.record_out(f, name) for f in facts],
        rejected=rejected,
        local_matches=matches,
    )


@router.post(
    "/connections/{connection_id}/patients/stage",
    response_model=StageOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_feature("ehr_integration"))],
)
async def stage_patient(
    connection_id: uuid.UUID, data: StageRequest, request: Request, user: Importer, session: TenantSession
) -> StageOut:
    await _require_integrated(session, user.org_id)
    conn = await service.get_connection(session, user.org_id, connection_id)
    prec, records, rejected = await staging.stage_from_ehr(
        session, conn, data.external_patient_id, set(data.include)
    )
    await _audit(
        session,
        request,
        user,
        "integration.patient_stage",
        prec.id,
        resource_type="external_record",
        metadata={"connection_id": str(conn.id), "records": len(records), "rejected": rejected},
    )
    return await _stage_out(session, user.org_id, prec.id, rejected)


@router.get("/staged", response_model=list[StagedRecordOut])
async def list_staged(
    user: Reader,
    session: TenantSession,
    status_filter: Annotated[
        str | None, Query(alias="status", pattern=r"^(staged|linked|rejected)$")
    ] = "staged",
    connection_id: uuid.UUID | None = None,
    patients_only: bool = True,
) -> list[StagedRecordOut]:
    out = await staging.list_records(session, user.org_id, status=status_filter, connection_id=connection_id)
    return [r for r in out if r.resource_type == "patient"] if patients_only else out


@router.get("/staged/{record_id}", response_model=StageOut)
async def staged_detail(record_id: uuid.UUID, user: Reader, session: TenantSession) -> StageOut:
    return await _stage_out(session, user.org_id, record_id)


@router.post("/staged/{record_id}/link", response_model=LinkOut)
async def link_staged(
    record_id: uuid.UUID, data: LinkRequest, request: Request, user: Importer, session: TenantSession
) -> LinkOut:
    out = await staging.link(session, user.org_id, user.id, record_id, data)
    await _audit(
        session,
        request,
        user,
        "patient.import_from_ehr",
        out.patient_id,
        resource_type="patient",
        patient_id=out.patient_id,
        metadata={"record_id": str(record_id), "action": data.action, "imported": out.imported},
    )
    return out


@router.post("/staged/reject", response_model=dict[str, int])
async def reject_staged(
    data: RejectRecords, request: Request, user: Importer, session: TenantSession
) -> dict[str, int]:
    n = await staging.reject(session, user.org_id, user.id, data.record_ids)
    await _audit(
        session,
        request,
        user,
        "integration.records_reject",
        None,
        resource_type="external_record",
        metadata={"count": n},
    )
    return {"rejected": n}


# --- inbound webhooks (no user session: authenticated by the connection's HMAC signature) -------------

INBOUND_TYPES = ("patient", "allergy", "condition", "medication", "observation", "encounter")


@webhooks.post("/inbound/{connection_id}", status_code=status.HTTP_202_ACCEPTED)
async def inbound_webhook(
    connection_id: uuid.UUID,
    request: Request,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_session, scope="function")],
) -> dict[str, Any]:
    body = await request.body()
    if len(body) > 1_000_000:
        raise AppError("The payload is too large.")
    org_id = (
        await session.execute(text("SELECT webhook_connection_org(:c)"), {"c": connection_id})
    ).scalar_one_or_none()
    if org_id is None:
        raise NotFound("Unknown webhook")
    await set_tenant(session, org_id)
    conn = await session.get(EhrConnection, connection_id)
    if conn is None:
        raise NotFound("Unknown webhook")
    ctx = context_for(conn)
    try:
        verify(
            HmacCredentials.model_validate(ctx.credentials).secret,
            request.headers.get("x-timestamp"),
            request.headers.get("x-signature"),
            body,
        )
    except (ConnectorError, ValueError):
        await audit(
            session,
            action="integration.webhook_rejected",
            organization_id=org_id,
            actor_type="integration",
            resource_type="ehr_connection",
            resource_id=conn.id,
            outcome="denied",
        )
        raise Unauthorized("Invalid webhook signature") from None
    try:
        payload = json.loads(body)
    except ValueError:
        raise AppError("The payload is not JSON.") from None
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        raise AppError("The payload needs a 'data' object.")
    rtype = data.get("resource_type")
    resource = data.get("resource")
    ext = data.get("external_id")
    if rtype not in INBOUND_TYPES or not isinstance(resource, dict) or not isinstance(ext, str) or not ext:
        raise AppError("data needs resource_type, external_id and resource.")
    rules = (await load_mappings(session, conn)).get(rtype, {}).get("inbound", [])
    if rules:
        resource, errors = apply([Rule.model_validate(r) for r in rules], resource, direction="inbound")
        if errors:
            raise AppError("The payload failed the inbound mapping: " + "; ".join(errors)[:200])
    resource["source"] = f"ehr:{conn.id}"
    if rtype == "patient":
        resource.setdefault("external_id", ext)
    canonical = staging.validate_inbound(rtype, resource)
    patient_ext = ext if rtype == "patient" else data.get("patient_external_id")
    rec = await staging.stage_record(
        session, conn, rtype, ext, canonical, patient_ext if isinstance(patient_ext, str) else None
    )
    await audit(
        session,
        action="integration.webhook_received",
        organization_id=org_id,
        actor_type="integration",
        resource_type="external_record",
        resource_id=rec.id,
        metadata={"resource_type": rtype},
    )
    response.headers["X-Record-Id"] = str(rec.id)
    return {"status": "staged", "record_id": str(rec.id)}
