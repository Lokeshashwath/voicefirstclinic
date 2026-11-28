"""Sync worker: claims due outbox jobs and delivers them (INTEGRATION_GUIDE.md section 6).

- Claiming is one SQL function (``claim_sync_jobs``) using ``FOR UPDATE SKIP LOCKED`` with a lease, so several
  workers never take the same job and a crashed worker's jobs are re-claimed after the lease runs out.
- Each job is then processed in a session bound to its organization (RLS applies as for a user request).
- transient / rate_limited: retried with exponential backoff and jitter, up to ``max_attempts``.
- auth: the connection is set to ``error`` (its jobs wait); the attempt is not counted.
- validation / unsupported / conflict / not_found: ``failed_permanent`` with an actionable message.
Nothing PHI-bearing is logged: job ids, codes and HTTP statuses only.
"""

from __future__ import annotations

import asyncio
import random
import time
import uuid
from datetime import timedelta
from typing import Any, cast

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_sessionmaker, set_tenant, utcnow
from app.integrations.canonical import DocType
from app.integrations.canonical.converters import NotSyncable, document_canonical, external_patient_id
from app.integrations.connectors.base import ConnectorError, connector_for
from app.integrations.contexts import context
from app.integrations.models import EhrConnection, SynchronizationJob, SynchronizationLog
from app.modules.audit.service import audit

log = structlog.get_logger(__name__)

BACKOFF_S = (60, 300, 900, 3600, 21600)  # 1m, 5m, 15m, 1h, then 6h
LEASE_S = 120


def backoff(attempt: int) -> timedelta:
    base = BACKOFF_S[min(max(attempt, 1), len(BACKOFF_S)) - 1]
    return timedelta(seconds=base * random.uniform(0.8, 1.2))  # noqa: S311  (jitter, not crypto)


def doc_type(value: str) -> DocType:
    if value in ("clinical_note", "prescription", "discharge_summary"):
        return cast(DocType, value)
    raise NotSyncable(f"Unknown document type {value}")


async def claim(session: AsyncSession, batch: int = 10) -> list[tuple[uuid.UUID, uuid.UUID]]:
    rows = (
        await session.execute(
            text("SELECT job_id, org_id FROM claim_sync_jobs(:n, :lease)"), {"n": batch, "lease": LEASE_S}
        )
    ).all()
    await session.commit()
    return [(r[0], r[1]) for r in rows]


async def _log(
    session: AsyncSession,
    job: SynchronizationJob,
    outcome: str,
    started: float,
    *,
    status: int | None = None,
    code: str | None = None,
    summary: dict[str, Any] | None = None,
) -> None:
    session.add(
        SynchronizationLog(
            organization_id=job.organization_id,
            job_id=job.id,
            attempt=job.attempt_count,
            request_summary=summary or {},
            response_status=status,
            outcome=outcome,
            error_code=code,
            duration_ms=int((time.monotonic() - started) * 1000),
        )
    )


async def process(job_id: uuid.UUID, org_id: uuid.UUID) -> str:
    """Deliver one claimed job. Returns its new status."""
    async with get_sessionmaker()() as session:
        await set_tenant(session, org_id)
        job = await session.get(SynchronizationJob, job_id, with_for_update=True)
        if job is None or job.status != "in_progress":
            return "skipped"
        conn = await session.get(EhrConnection, job.connection_id)
        assert conn is not None
        started = time.monotonic()
        summary = {
            "connector": conn.connector_type,
            "resource": job.local_resource_type,
            "operation": job.operation,
        }
        try:
            if conn.status != "active":
                raise ConnectorError(
                    "auth" if conn.status == "error" else "transient", f"The connection is {conn.status}."
                )
            ctx = await context(session, conn)
            doc, patient_id = await document_canonical(
                session,
                doc_type(job.local_resource_type),
                job.local_resource_id,
                job.local_version,
                with_pdf=True,
            )
            ext_patient = await external_patient_id(session, org_id, patient_id, conn.id)
            result = await connector_for(conn.connector_type, ctx).push_document(
                doc, job.idempotency_key, ext_patient
            )
        except NotSyncable as exc:
            job.status, job.last_error_code, job.last_error_message = (
                "failed_permanent",
                "not_syncable",
                str(exc)[:500],
            )
            job.completed_at, job.lease_expires_at = utcnow(), None
            await _log(session, job, "failed_permanent", started, code="not_syncable", summary=summary)
        except ConnectorError as exc:
            await _handle_error(session, job, conn, exc, started, summary)
        except Exception:  # an unexpected bug must not lose the job: retry it, and log only ids
            log.exception("sync_job_crashed", job_id=str(job.id))
            await _handle_error(
                session,
                job,
                conn,
                ConnectorError("transient", "Internal error while sending"),
                started,
                summary,
                code="internal",
            )
        else:
            job.status, job.external_id = "succeeded", result.external_id
            job.external_resource_type = result.external_resource_type
            job.last_error_code = job.last_error_message = None
            job.completed_at, job.lease_expires_at = utcnow(), None
            await _log(
                session,
                job,
                "succeeded",
                started,
                status=result.raw_status_code,
                summary={**summary, "result": result.status, "requests": result.requests},
            )
            await audit(
                session,
                action="sync.succeeded",
                organization_id=org_id,
                actor_type="integration",
                resource_type=job.local_resource_type,
                resource_id=job.local_resource_id,
                patient_id=patient_id,
                metadata={"job_id": str(job.id), "connection_id": str(conn.id), "result": result.status},
            )
        await session.commit()
        log.info("sync_job_processed", job_id=str(job.id), status=job.status, code=job.last_error_code)
        return job.status


async def _handle_error(
    session: AsyncSession,
    job: SynchronizationJob,
    conn: EhrConnection,
    exc: ConnectorError,
    started: float,
    summary: dict[str, Any],
    *,
    code: str | None = None,
) -> None:
    job.last_error_code = code or exc.kind
    job.last_error_message = exc.message[:500]
    job.lease_expires_at = None
    if exc.kind == "auth":
        job.attempt_count = max(job.attempt_count - 1, 0)  # not the job's fault: do not use up its attempts
        job.status, job.next_attempt_at = "failed_retryable", utcnow() + backoff(1)
        if conn.status == "active":
            conn.status = "error"
            conn.status_reason = "Authentication failed. Update the credentials and test the connection."
            await audit(
                session,
                action="integration.connection_error",
                organization_id=job.organization_id,
                actor_type="integration",
                resource_type="ehr_connection",
                resource_id=conn.id,
                outcome="error",
                metadata={"reason": "auth", "job_id": str(job.id)},
            )
    elif exc.retryable:
        if job.attempt_count >= job.max_attempts:
            job.status, job.completed_at = "failed_permanent", utcnow()
            job.last_error_message = f"Gave up after {job.attempt_count} attempts. Last error: {exc.message}"[
                :500
            ]
        else:
            job.status, job.next_attempt_at = "failed_retryable", utcnow() + backoff(job.attempt_count)
    else:
        job.status, job.completed_at = "failed_permanent", utcnow()
    await _log(
        session, job, job.status, started, status=exc.status_code, code=job.last_error_code, summary=summary
    )


async def run_once(batch: int = 10) -> dict[str, int]:
    async with get_sessionmaker()() as session:
        claimed = await claim(session, batch)
    counts: dict[str, int] = {}
    for job_id, org_id in claimed:
        status = await process(job_id, org_id)
        counts[status] = counts.get(status, 0) + 1
    return counts


async def run_forever(interval_s: float) -> None:
    """In-process loop for single-process deployments (JOB_RUNNER=inline). Celery beat polls in production."""
    while True:
        try:
            await run_once()
        except Exception:
            log.exception("sync_poll_failed")
        await asyncio.sleep(interval_s)
