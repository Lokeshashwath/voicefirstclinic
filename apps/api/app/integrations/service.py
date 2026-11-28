"""Integration service: connections, capability discovery, mappings, jobs and the sync status of documents."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import encrypt_json
from app.core.db import utcnow
from app.core.errors import AppError, Conflict, NotFound
from app.integrations.auth import forget_token, validate_credentials
from app.integrations.connectors.base import (
    Capabilities,
    ConnectionTestResult,
    ConnectorError,
    connector_for,
)
from app.integrations.contexts import context, load_mappings
from app.integrations.mapping import MappingError, Rule, apply, validate_rule
from app.integrations.models import EhrConnection, EhrFieldMapping, SynchronizationJob, SynchronizationLog
from app.integrations.schemas import (
    ConnectionCreate,
    ConnectionOut,
    ConnectionUpdate,
    DryRunIn,
    DryRunOut,
    JobCounts,
    JobDetail,
    JobLogOut,
    JobOut,
    MappingIn,
    MappingOut,
)
from app.modules.organizations.models import Organization

ACTION_HINTS = {
    "auth": "Update the connection's credentials and run the connection test. Queued jobs resume after that.",
    "validation": "The EHR refused the content. Check the field mappings or the linked patient, then retry.",
    "unsupported": "The EHR does not support this operation. Check the discovered capabilities.",
    "conflict": "The EHR reports a conflict. Check the record in the EHR before retrying.",
    "not_found": "The EHR could not find a referenced record (often the patient). Re-link it, then retry.",
    "not_syncable": "The document changed or is no longer approved. Approve the current version to send it.",
    "transient": "The EHR could not be reached. It will be retried automatically.",
    "rate_limited": "The EHR asked us to slow down. It will be retried automatically.",
    "internal": "An internal error occurred. It will be retried automatically.",
}


async def get_connection(session: AsyncSession, org_id: uuid.UUID, connection_id: uuid.UUID) -> EhrConnection:
    conn = (
        await session.execute(
            select(EhrConnection).where(
                EhrConnection.organization_id == org_id, EhrConnection.id == connection_id
            )
        )
    ).scalar_one_or_none()
    if conn is None:
        raise NotFound("Connection not found")
    return conn


async def _counts(session: AsyncSession, org_id: uuid.UUID) -> dict[uuid.UUID, JobCounts]:
    now = utcnow()
    rows = (
        await session.execute(
            select(
                SynchronizationJob.connection_id, SynchronizationJob.status, SynchronizationJob.completed_at
            ).where(
                SynchronizationJob.organization_id == org_id,
                (SynchronizationJob.completed_at.is_(None))
                | (SynchronizationJob.completed_at >= now - timedelta(days=7)),
            )
        )
    ).all()
    out: dict[uuid.UUID, JobCounts] = {}
    for cid, status, done in rows:
        c = out.setdefault(cid, JobCounts())
        if status in ("pending", "in_progress", "failed_retryable"):
            c.queued += 1
        if status == "failed_retryable":
            c.failed += 1
        if status == "failed_permanent":
            c.failed += 1
            c.action_needed += 1
        if status == "succeeded" and done is not None:
            c.succeeded_7d += 1
            if done >= now - timedelta(hours=24):
                c.succeeded_24h += 1
    return out


def to_out(conn: EhrConnection, counts: JobCounts | None = None, public_base: str = "") -> ConnectionOut:
    return ConnectionOut(
        id=conn.id,
        name=conn.name,
        connector_type=conn.connector_type,
        base_url=conn.base_url,
        auth_type=conn.auth_type,
        has_credentials=conn.credentials_enc is not None,
        settings={k: v for k, v in (conn.settings or {}).items() if not k.startswith("_")},
        capabilities=Capabilities.model_validate(conn.capabilities or {}),
        sync_policy=dict(conn.sync_policy or {}),
        status=conn.status,
        status_reason=conn.status_reason,
        last_tested_at=conn.last_tested_at,
        last_test_result=ConnectionTestResult.model_validate(conn.last_test_result)
        if conn.last_test_result
        else None,
        counts=counts or JobCounts(),
        inbound_url=f"{public_base}/api/v1/webhooks/inbound/{conn.id}"
        if conn.connector_type == "webhook"
        else None,
        created_at=conn.created_at,
        updated_at=conn.updated_at,
    )


async def list_connections(session: AsyncSession, org_id: uuid.UUID) -> list[ConnectionOut]:
    conns = (
        await session.execute(
            select(EhrConnection)
            .where(EhrConnection.organization_id == org_id)
            .order_by(EhrConnection.created_at)
        )
    ).scalars()
    counts = await _counts(session, org_id)
    return [to_out(c, counts.get(c.id)) for c in conns]


def _encrypt(connection_id: uuid.UUID, creds: dict[str, Any]) -> bytes | None:
    del connection_id  # the blob is bound to the row by being stored in it; keys are never logged or returned
    return encrypt_json(creds) if creds else None


def _check_settings(connector_type: str, settings: dict[str, Any]) -> dict[str, Any]:
    if any(k.startswith("_") for k in settings):
        raise AppError("Settings keys starting with '_' are reserved.")
    if connector_type == "rest":
        from app.integrations.connectors.rest import RestSettings

        try:
            RestSettings.model_validate(
                {k: v for k, v in settings.items() if k in ("endpoints", "idempotency_header")}
            )
        except ValueError as exc:
            raise AppError(f"Invalid REST endpoint settings: {str(exc)[:200]}") from None
    if connector_type == "fhir_r4" and settings.get("document_format", "auto") not in (
        "auto",
        "composition_bundle",
        "document_reference",
    ):
        raise AppError("document_format must be auto, composition_bundle or document_reference.")
    if connector_type == "webhook" and settings.get("auth_type") not in (None, "hmac"):
        raise AppError("Webhooks are signed with HMAC.")
    return settings


async def create_connection(
    session: AsyncSession, org_id: uuid.UUID, user_id: uuid.UUID, data: ConnectionCreate
) -> EhrConnection:
    if data.connector_type == "webhook" and data.auth_type != "hmac":
        raise AppError("Webhook connections must use HMAC signing (auth_type 'hmac').")
    if data.connector_type == "hl7v2" and not data.base_url.startswith("mllp://"):
        raise AppError("HL7 v2 connections need an mllp://host:port address.")
    if data.connector_type != "hl7v2" and data.base_url.startswith("mllp://"):
        raise AppError("Only HL7 v2 connections use mllp://.")
    try:
        creds = validate_credentials(data.auth_type, data.credentials)
    except ConnectorError as exc:
        raise AppError(exc.message) from None
    conn = EhrConnection(
        id=uuid.uuid4(),
        organization_id=org_id,
        name=data.name,
        connector_type=data.connector_type,
        base_url=data.base_url,
        auth_type=data.auth_type,
        settings=_check_settings(data.connector_type, data.settings),
        sync_policy={str(k): str(v) for k, v in data.sync_policy.items()},
        status="draft",
        created_by=user_id,
    )
    conn.credentials_enc = _encrypt(conn.id, creds)
    session.add(conn)
    await session.flush()
    return conn


async def update_connection(
    session: AsyncSession, conn: EhrConnection, data: ConnectionUpdate
) -> EhrConnection:
    changed_access = False
    if data.name is not None:
        conn.name = data.name
    if data.base_url is not None and data.base_url != conn.base_url:
        if (conn.connector_type == "hl7v2") != data.base_url.startswith("mllp://"):
            raise AppError("HL7 v2 connections, and only they, use mllp:// addresses.")
        conn.base_url, changed_access = data.base_url, True
    if data.auth_type is not None and data.auth_type != conn.auth_type:
        if data.credentials is None and data.auth_type != "none":
            raise AppError("Give the credentials for the new authentication type.")
        conn.auth_type, changed_access = data.auth_type, True
    if data.credentials is not None:
        try:
            conn.credentials_enc = _encrypt(conn.id, validate_credentials(conn.auth_type, data.credentials))
        except ConnectorError as exc:
            raise AppError(exc.message) from None
        changed_access = True
    if data.settings is not None:
        conn.settings = _check_settings(conn.connector_type, data.settings)
        changed_access = True
    if data.sync_policy is not None:
        conn.sync_policy = {str(k): str(v) for k, v in data.sync_policy.items()}
    if changed_access:
        forget_token(conn.id)
        if conn.status == "active":
            conn.status, conn.status_reason = (
                "draft",
                "Settings changed. Test the connection to use it again.",
            )
    await session.flush()
    return conn


async def test_connection(
    session: AsyncSession, conn: EhrConnection
) -> tuple[ConnectionTestResult, Capabilities | None]:
    """Test, then discover capabilities. A passing test activates the connection (queued jobs resume)."""
    forget_token(conn.id)
    try:
        connector = connector_for(conn.connector_type, await context(session, conn))
        result = await connector.test_connection()
        caps = await connector.discover_capabilities() if result.ok else None
    except ConnectorError as exc:
        result, caps = (
            ConnectionTestResult(ok=False, reachable=False, authenticated=False, message=exc.message),
            None,
        )
    conn.last_tested_at = utcnow()
    conn.last_test_result = result.model_dump(mode="json")
    if caps is not None:
        conn.capabilities = caps.model_dump(mode="json")
    if result.ok and conn.status in ("draft", "error"):
        conn.status, conn.status_reason = "active", None
    elif not result.ok and conn.status == "active":
        conn.status, conn.status_reason = "error", result.message[:300]
    await session.flush()
    return result, caps


async def set_paused(session: AsyncSession, conn: EhrConnection, paused: bool) -> EhrConnection:
    if paused:
        if conn.status == "active":
            conn.status, conn.status_reason = "paused", "Paused by an administrator."
    elif conn.status == "paused":
        conn.status, conn.status_reason = "active", None
    await session.flush()
    return conn


# --- mappings ----------------------------------------------------------------------------------------


async def list_mappings(session: AsyncSession, conn: EhrConnection) -> list[MappingOut]:
    rows = (
        await session.execute(
            select(EhrFieldMapping)
            .where(
                EhrFieldMapping.organization_id == conn.organization_id,
                EhrFieldMapping.connection_id == conn.id,
                EhrFieldMapping.is_active.is_(True),
            )
            .order_by(EhrFieldMapping.resource_type, EhrFieldMapping.direction, EhrFieldMapping.created_at)
        )
    ).scalars()
    return [
        MappingOut(
            id=m.id,
            resource_type=m.resource_type,
            direction=m.direction,
            canonical_path=m.canonical_path,
            external_path=m.external_path,
            transform=m.transform,
            transform_params=m.transform_params,
            required=m.required,
            version=m.version,
            is_active=m.is_active,
        )
        for m in rows
    ]


def _rules(items: list[MappingIn]) -> list[Rule]:
    rules = [Rule.model_validate(m.model_dump(exclude={"resource_type", "direction"})) for m in items]
    for r in rules:
        try:
            validate_rule(r)
        except MappingError as exc:
            raise AppError(str(exc)) from None
    return rules


async def replace_mappings(
    session: AsyncSession, conn: EhrConnection, items: list[MappingIn]
) -> list[MappingOut]:
    """Versioned: the previous rows are kept inactive; the new set gets the next version number."""
    _rules(items)
    current = (
        await session.execute(
            select(func.coalesce(func.max(EhrFieldMapping.version), 0)).where(
                EhrFieldMapping.organization_id == conn.organization_id,
                EhrFieldMapping.connection_id == conn.id,
            )
        )
    ).scalar_one()
    for old in (
        await session.execute(
            select(EhrFieldMapping).where(
                EhrFieldMapping.organization_id == conn.organization_id,
                EhrFieldMapping.connection_id == conn.id,
                EhrFieldMapping.is_active.is_(True),
            )
        )
    ).scalars():
        old.is_active = False
    for m in items:
        session.add(
            EhrFieldMapping(
                organization_id=conn.organization_id,
                connection_id=conn.id,
                version=int(current) + 1,
                is_active=True,
                **m.model_dump(),
            )
        )
    await session.flush()
    if conn.connector_type == "rest" and conn.status == "active":
        conn.status, conn.status_reason = "draft", "Mappings changed. Test the connection to use it again."
    return await list_mappings(session, conn)


async def dry_run(session: AsyncSession, conn: EhrConnection, data: DryRunIn) -> DryRunOut:
    if data.mappings is not None:
        rules = _rules(
            [
                m
                for m in data.mappings
                if m.resource_type == data.resource_type and m.direction == data.direction
            ]
        )
    else:
        raw = (await load_mappings(session, conn)).get(data.resource_type, {}).get(data.direction, [])
        rules = [Rule.model_validate(r) for r in raw]
    if not rules:
        return DryRunOut(
            ok=False, output={}, errors=[f"No {data.direction} mappings for {data.resource_type}"]
        )
    output, errors = apply(rules, data.sample, direction=data.direction)
    if not errors and data.direction == "inbound":
        errors = _validate_canonical(data.resource_type, output)
    return DryRunOut(ok=not errors, output=output, errors=errors)


def _validate_canonical(resource_type: str, output: dict[str, Any]) -> list[str]:
    from pydantic import BaseModel, ValidationError

    from app.integrations.canonical import (
        CanonicalAllergy,
        CanonicalCondition,
        CanonicalMedicationStatement,
        CanonicalPatient,
    )

    models: dict[str, type[BaseModel]] = {
        "patient": CanonicalPatient,
        "allergy": CanonicalAllergy,
        "condition": CanonicalCondition,
        "medication": CanonicalMedicationStatement,
    }
    model = models.get(resource_type)
    if model is None:
        return []
    try:
        model.model_validate(output)
    except ValidationError as exc:
        return [f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()][:20]
    return []


# --- jobs ------------------------------------------------------------------------------------------


def job_out(job: SynchronizationJob, conn_name: str) -> JobOut:
    hint = (
        ACTION_HINTS.get(job.last_error_code or "")
        if job.status in ("failed_permanent", "failed_retryable")
        else None
    )
    return JobOut(
        id=job.id,
        connection_id=job.connection_id,
        connection_name=conn_name,
        direction=job.direction,
        operation=job.operation,
        local_resource_type=job.local_resource_type,
        local_resource_id=job.local_resource_id,
        local_version=job.local_version,
        external_resource_type=job.external_resource_type,
        external_id=job.external_id,
        status=job.status,
        attempt_count=job.attempt_count,
        max_attempts=job.max_attempts,
        next_attempt_at=job.next_attempt_at if job.status in ("pending", "failed_retryable") else None,
        last_error_code=job.last_error_code,
        last_error_message=job.last_error_message,
        action_hint=hint,
        created_at=job.created_at,
        completed_at=job.completed_at,
    )


async def list_jobs(
    session: AsyncSession,
    org_id: uuid.UUID,
    *,
    connection_id: uuid.UUID | None = None,
    status: str | None = None,
    resource_type: str | None = None,
    resource_id: uuid.UUID | None = None,
    limit: int = 100,
) -> list[JobOut]:
    stmt = (
        select(SynchronizationJob, EhrConnection.name)
        .join(EhrConnection, EhrConnection.id == SynchronizationJob.connection_id)
        .where(SynchronizationJob.organization_id == org_id)
        .order_by(SynchronizationJob.created_at.desc())
        .limit(limit)
    )
    if connection_id:
        stmt = stmt.where(SynchronizationJob.connection_id == connection_id)
    if status == "failed":
        stmt = stmt.where(SynchronizationJob.status.in_(("failed_retryable", "failed_permanent")))
    elif status == "queued":
        stmt = stmt.where(SynchronizationJob.status.in_(("pending", "in_progress", "failed_retryable")))
    elif status:
        stmt = stmt.where(SynchronizationJob.status == status)
    if resource_type:
        stmt = stmt.where(SynchronizationJob.local_resource_type == resource_type)
    if resource_id:
        stmt = stmt.where(SynchronizationJob.local_resource_id == resource_id)
    return [job_out(j, name) for j, name in (await session.execute(stmt)).all()]


async def get_job(
    session: AsyncSession, org_id: uuid.UUID, job_id: uuid.UUID
) -> tuple[SynchronizationJob, str]:
    row = (
        await session.execute(
            select(SynchronizationJob, EhrConnection.name)
            .join(EhrConnection, EhrConnection.id == SynchronizationJob.connection_id)
            .where(SynchronizationJob.organization_id == org_id, SynchronizationJob.id == job_id)
        )
    ).first()
    if row is None:
        raise NotFound("Job not found")
    return row[0], row[1]


async def job_detail(session: AsyncSession, org_id: uuid.UUID, job_id: uuid.UUID) -> JobDetail:
    job, name = await get_job(session, org_id, job_id)
    logs = (
        await session.execute(
            select(SynchronizationLog)
            .where(SynchronizationLog.organization_id == org_id, SynchronizationLog.job_id == job.id)
            .order_by(SynchronizationLog.created_at)
        )
    ).scalars()
    return JobDetail(
        **job_out(job, name).model_dump(),
        logs=[
            JobLogOut(
                attempt=lg.attempt,
                outcome=lg.outcome,
                response_status=lg.response_status,
                error_code=lg.error_code,
                duration_ms=lg.duration_ms,
                request_summary=lg.request_summary,
                created_at=lg.created_at,
            )
            for lg in logs
        ],
    )


async def retry_job(session: AsyncSession, org_id: uuid.UUID, job_id: uuid.UUID) -> JobOut:
    job, name = await get_job(session, org_id, job_id)
    if job.status not in ("failed_permanent", "failed_retryable", "cancelled"):
        raise Conflict(f"A {job.status.replace('_', ' ')} job cannot be retried.")
    job.status, job.next_attempt_at, job.attempt_count = "pending", utcnow(), 0
    job.completed_at = None
    await session.flush()
    return job_out(job, name)


async def cancel_job(session: AsyncSession, org_id: uuid.UUID, job_id: uuid.UUID) -> JobOut:
    job, name = await get_job(session, org_id, job_id)
    if job.status not in ("pending", "failed_retryable", "failed_permanent"):
        raise Conflict(f"A {job.status.replace('_', ' ')} job cannot be cancelled.")
    job.status, job.completed_at = "cancelled", utcnow()
    await session.flush()
    return job_out(job, name)


async def is_integrated(session: AsyncSession, org_id: uuid.UUID) -> bool:
    org = await session.get(Organization, org_id)
    return org is not None and org.operating_mode in ("integrated", "hybrid")
