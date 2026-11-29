"""Celery runs each job in a new event loop: consecutive jobs must each get working database and Redis clients."""

from __future__ import annotations

from sqlalchemy import text

from app.core.db import get_sessionmaker
from app.core.redis import get_redis
from app.workers.celery_app import run_async


async def _touch_database_and_redis() -> int:
    async with get_sessionmaker()() as session:
        one = (await session.execute(text("SELECT 1"))).scalar_one()
    await get_redis().ping()
    return int(one)


def test_consecutive_jobs_each_get_working_clients() -> None:
    assert [run_async(_touch_database_and_redis()) for _ in range(3)] == [1, 1, 1]
