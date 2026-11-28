"""EHR sync: Celery beat polls the outbox (queue "sync"). The worker lives in app.integrations.worker."""

from __future__ import annotations

import structlog

from app.workers.celery_app import celery_app, run_async

log = structlog.get_logger(__name__)


@celery_app.task(name="app.workers.tasks.sync.poll")
def poll() -> dict[str, int]:
    from app.integrations.worker import run_once

    counts = run_async(run_once(batch=25))
    if counts:
        log.info("sync_poll", **counts)
    return counts
