"""Alembic environment. Migrations run as the database OWNER role (DATABASE_OWNER_URL)."""

from __future__ import annotations

import asyncio
import os

from alembic import context
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import get_settings
from app.models_registry import Base

config = context.config
target_metadata = Base.metadata

# Partitions are created by SQL functions, not modelled in SQLAlchemy.
_IGNORED_TABLE_PREFIXES = ("audit_logs_", "ai_usage_records_")


def include_object(obj: object, name: str | None, type_: str, reflected: bool, compare_to: object) -> bool:
    return not (type_ == "table" and name and name.startswith(_IGNORED_TABLE_PREFIXES))


def _url() -> str:
    return os.environ.get("ALEMBIC_DATABASE_URL") or get_settings().database_owner_url


def run_migrations_offline() -> None:
    context.configure(
        url=_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        include_object=include_object,
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def _do_run(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        include_object=include_object,
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    engine = create_async_engine(_url())
    async with engine.connect() as connection:
        await connection.run_sync(_do_run)
    await engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
