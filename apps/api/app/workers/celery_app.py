"""Celery application: queues ai, pdf, sync, maintenance (ADR-0009).

Durable state lives in PostgreSQL; Redis only carries messages.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Coroutine
from typing import Any, TypeVar

from celery import Celery
from celery.schedules import crontab

from app.core.config import get_settings

T = TypeVar("T")

settings = get_settings()

celery_app = Celery("clinical_copilot", broker=settings.redis_url, backend=settings.redis_url)
celery_app.conf.update(
    task_default_queue="maintenance",
    task_routes={
        "app.workers.tasks.maintenance.*": {"queue": "maintenance"},
        "app.workers.tasks.jobs.run": {"queue": "ai"},
        "app.workers.tasks.sync.*": {"queue": "sync"},
    },
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    task_serializer="json",
    accept_content=["json"],
    result_expires=3600,
    timezone="UTC",
    beat_schedule={
        "ensure-partitions-daily": {
            "task": "app.workers.tasks.maintenance.ensure_partitions",
            "schedule": crontab(hour=1, minute=0),
        },
        "sync-outbox-poll": {"task": "app.workers.tasks.sync.poll", "schedule": 15.0},
        "purge-retention-nightly": {
            "task": "app.workers.tasks.maintenance.purge_retention",
            "schedule": crontab(hour=2, minute=30),
        },
        "aggregate-usage-nightly": {
            "task": "app.workers.tasks.maintenance.aggregate_usage",
            "schedule": crontab(hour=2, minute=0),
        },
        "purge-expired-auth-daily": {
            "task": "app.workers.tasks.maintenance.purge_expired_auth",
            "schedule": crontab(hour=1, minute=30),
        },
    },
)
celery_app.conf.include = [
    "app.workers.tasks.maintenance",
    "app.workers.tasks.jobs",
    "app.workers.tasks.sync",
]


def _reset_loop_bound_clients() -> None:
    from app.core import db, redis

    db.get_engine.cache_clear()
    db.get_sessionmaker.cache_clear()
    redis.get_redis.cache_clear()


async def _close_loop_bound_clients() -> None:
    """Close this loop's database pool and Redis client while the loop is still running."""
    from app.core import db, redis

    if db.get_engine.cache_info().currsize:
        with contextlib.suppress(Exception):
            await db.get_engine().dispose()
    if redis.get_redis.cache_info().currsize:
        with contextlib.suppress(Exception):
            await redis.get_redis().aclose()  # type: ignore[attr-defined]  # redis 8 has it; stubs lag


def run_async(coro: Coroutine[Any, Any, T]) -> T:
    """Celery tasks are sync; run our async service code in a fresh loop.

    The database engine and the Redis client are bound to the loop that created them, and every task gets a
    new loop. So each task starts with fresh clients and closes them before its loop ends; otherwise the
    second task a worker runs fails on the first task's closed loop ("Event loop is closed").
    """

    async def with_fresh_clients() -> T:
        try:
            return await coro
        finally:
            await _close_loop_bound_clients()

    _reset_loop_bound_clients()
    try:
        return asyncio.run(with_fresh_clients())
    finally:
        _reset_loop_bound_clients()
