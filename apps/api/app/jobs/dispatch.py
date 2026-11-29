"""Background job dispatch (ADR-0009).

- JOB_RUNNER=celery: the job is sent to a Celery worker (durable across API restarts; production).
- JOB_RUNNER=inline: the job runs as an asyncio task in this process (tests, single-process dev).
Job state that matters (e.g. a note's generation_status) is always persisted in PostgreSQL, so a
lost job is visible and can be retried rather than silently disappearing.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from typing import Any

import structlog

from app.core.config import get_settings

log = structlog.get_logger(__name__)

Handler = Callable[[dict[str, Any]], Coroutine[Any, Any, None]]
_HANDLERS: dict[str, Handler] = {}
_INLINE: set[asyncio.Task[None]] = set()


def job(name: str) -> Callable[[Handler], Handler]:
    def register(fn: Handler) -> Handler:
        _HANDLERS[name] = fn
        return fn

    return register


def get_handler(name: str) -> Handler:
    load_handlers()
    return _HANDLERS[name]


def load_handlers() -> None:
    import app.modules.discharge.jobs
    import app.modules.prescriptions.jobs
    import app.modules.scribe.jobs  # noqa: F401  (registers scribe.generate)


async def _run_inline(name: str, payload: dict[str, Any]) -> None:
    try:
        await get_handler(name)(payload)
    except Exception:
        log.exception("inline_job_failed", job=name)


async def enqueue(name: str, payload: dict[str, Any]) -> None:
    if get_settings().job_runner == "inline":
        task = asyncio.create_task(_run_inline(name, payload))
        _INLINE.add(task)
        task.add_done_callback(_INLINE.discard)
        return
    from app.workers.celery_app import celery_app

    celery_app.send_task("app.workers.tasks.jobs.run", args=[name, payload], queue="ai")


async def drain() -> None:
    """Tests: wait for inline jobs to finish."""
    while _INLINE:
        await asyncio.gather(*list(_INLINE), return_exceptions=True)
