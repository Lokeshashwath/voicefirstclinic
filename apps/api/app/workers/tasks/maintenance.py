"""Maintenance tasks: partition creation and expired auth cleanup."""

from __future__ import annotations

from datetime import timedelta

import structlog
from sqlalchemy import delete, or_, text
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
