"""Maintenance tasks: partition creation and expired auth cleanup."""

from __future__ import annotations

from datetime import timedelta

import structlog
from sqlalchemy import delete, or_, select, text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import get_settings
from app.core.db import utcnow
from app.modules.auth.models import AuthSession, AuthToken
from app.workers.celery_app import celery_app, run_async

log = structlog.get_logger(__name__)

PARTITIONED_TABLES = ("audit_logs", "ai_usage_records")


async def _ensure_partitions(months_ahead: int = 3) -> int:
    engine = create_async_engine(get_settings().database_url)
    created = 0
    async with engine.begin() as conn:
        for table in PARTITIONED_TABLES:
            created += (
                await conn.execute(
                    text("SELECT ensure_monthly_partitions(:t, :m)"), {"t": table, "m": months_ahead}
                )
            ).scalar_one()
    await engine.dispose()
    return created


async def _purge_expired_auth() -> int:
    engine = create_async_engine(get_settings().database_url)
    cutoff = utcnow() - timedelta(days=30)
    async with engine.begin() as conn:
        s = await conn.execute(
            delete(AuthSession).where(or_(AuthSession.expires_at < cutoff, AuthSession.revoked_at < cutoff))
        )
        t = await conn.execute(delete(AuthToken).where(AuthToken.expires_at < cutoff))
    await engine.dispose()
    return int(s.rowcount or 0) + int(t.rowcount or 0)


async def _aggregate_usage() -> int:
    """Nightly: write this month's usage into usage_counters for every organization (Phase 6.1)."""
    from app.core.db import get_sessionmaker, set_tenant
    from app.modules.billing.service import aggregate
    from app.modules.organizations.models import Organization

    async with get_sessionmaker()() as session:
        org_ids = list((await session.execute(select(Organization.id))).scalars())
        for org_id in org_ids:
            await set_tenant(session, org_id)
            await aggregate(session, org_id)
            await session.commit()
    return len(org_ids)


async def _purge_retention() -> int:
    """Nightly: delete what has outlived each organization's retention settings; report in the audit log."""
    from app.core.db import get_sessionmaker, set_tenant
    from app.modules.audit.service import audit
    from app.modules.organizations.models import Organization
    from app.modules.privacy.service import purge_retention

    async with get_sessionmaker()() as session:
        org_ids = list((await session.execute(select(Organization.id))).scalars())
        for org_id in org_ids:
            await set_tenant(session, org_id)
            counts = await purge_retention(session, org_id)
            await audit(
                session,
                action="retention.purge",
                organization_id=org_id,
                actor_type="system",
                metadata={"counts": counts, "trigger": "schedule"},
            )
            await session.commit()
    return len(org_ids)


@celery_app.task(name="app.workers.tasks.maintenance.purge_retention")
def purge_retention_task() -> int:
    n = run_async(_purge_retention())
    log.info("retention_purged", organizations=n)
    return int(n)


@celery_app.task(name="app.workers.tasks.maintenance.aggregate_usage")
def aggregate_usage() -> int:
    n = run_async(_aggregate_usage())
    log.info("usage_aggregated", organizations=n)
    return int(n)


@celery_app.task(name="app.workers.tasks.maintenance.ensure_partitions")
def ensure_partitions() -> int:
    created = run_async(_ensure_partitions())
    log.info("partitions_ensured", created=created)
    return int(created)


@celery_app.task(name="app.workers.tasks.maintenance.purge_expired_auth")
def purge_expired_auth() -> int:
    removed = run_async(_purge_expired_auth())
    log.info("expired_auth_purged", removed=removed)
    return int(removed)
