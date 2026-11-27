"""Celery entry point for application jobs (see app/jobs/dispatch.py)."""

from __future__ import annotations

from typing import Any

from app.jobs.dispatch import get_handler
from app.workers.celery_app import celery_app, run_async


@celery_app.task(name="app.workers.tasks.jobs.run", acks_late=True)
def run(name: str, payload: dict[str, Any]) -> None:
    run_async(get_handler(name)(payload))
