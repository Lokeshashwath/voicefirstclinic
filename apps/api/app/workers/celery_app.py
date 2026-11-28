"""Celery application: queues ai, pdf, sync, maintenance (ADR-0009).

Durable state lives in PostgreSQL; Redis only carries messages.
"""

from __future__ import annotations

import asyncio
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


def run_async(coro: Coroutine[Any, Any, T]) -> T:
    """Celery tasks are sync; run our async service code in a fresh loop."""
    return asyncio.run(coro)
