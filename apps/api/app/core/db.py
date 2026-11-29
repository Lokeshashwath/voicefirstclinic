"""Async SQLAlchemy engine/session and the tenant (RLS) session hook.

Every request runs in one transaction. For tenant-scoped work we call
``set_config('app.current_org_id', <org>, true)`` (transaction-local, the parameterised
equivalent of SET LOCAL) so PostgreSQL row-level security policies apply.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from functools import lru_cache

from sqlalchemy import DateTime, MetaData, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.core.config import get_settings

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


def utcnow() -> datetime:
    return datetime.now(UTC)


def new_uuid() -> uuid.UUID:
    """Time-ordered UUIDv7 (index friendly)."""
    return uuid.uuid7() if hasattr(uuid, "uuid7") else _uuid7()


def _uuid7() -> uuid.UUID:
    """RFC 9562 UUIDv7: 48-bit unix ms timestamp, version 7, variant 10, 74 random bits."""
    import os
    import time

    ms = time.time_ns() // 1_000_000
    rand_a = int.from_bytes(os.urandom(2), "big") & 0x0FFF
    rand_b = int.from_bytes(os.urandom(8), "big") & ((1 << 62) - 1)
    value = ((ms & ((1 << 48) - 1)) << 80) | (0x7 << 76) | (rand_a << 64) | (0b10 << 62) | rand_b
    return uuid.UUID(int=value)


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow, server_default=text("now()")
    )


@lru_cache
def get_engine() -> AsyncEngine:
    settings = get_settings()
    return create_async_engine(
        settings.database_url,
        pool_size=settings.db_pool_size,
        pool_pre_ping=True,
        connect_args={"server_settings": {"application_name": "clinical-copilot-api"}},
    )


@lru_cache
def get_sessionmaker() -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(get_engine(), expire_on_commit=False, autoflush=False)


async def set_tenant(session: AsyncSession, organization_id: uuid.UUID | None) -> None:
    """Bind the current transaction to a tenant for RLS. ``None`` clears it."""
    await session.execute(
        text("SELECT set_config('app.current_org_id', :org, true)"),
        {"org": str(organization_id) if organization_id else ""},
    )


def platform_role_name() -> str:
    """The narrower role of the platform console (migration 0013): ``<application role>_platform``."""
    from sqlalchemy.engine import make_url

    user = make_url(get_settings().database_url).username or "app_user"
    if not user.replace("_", "").isalnum():
        raise ValueError("Unexpected database user name")
    return f"{user}_platform"


async def use_platform_role(session: AsyncSession) -> None:
    """Run the rest of this request as the platform role: tenant-lifecycle tables only, no clinical data.

    ``SET LOCAL`` ends with the transaction, so the role is set again whenever the session begins a new one.
    """
    from sqlalchemy import event

    statement = f'SET LOCAL ROLE "{platform_role_name()}"'

    def _reapply(_session: object, _transaction: object, connection: object) -> None:
        connection.exec_driver_sql(statement)  # type: ignore[attr-defined]

    event.listen(session.sync_session, "after_begin", _reapply)
    await session.execute(text(statement))


async def get_session() -> AsyncIterator[AsyncSession]:
    """Request-scoped session: commit on success, roll back on error.

    Declare it with ``Depends(get_session, scope="function")`` (see ``app.core.deps``) so the commit runs
    BEFORE the response is sent. With FastAPI's default "request" scope the code after ``yield`` runs after
    the response: a client could read stale data right after a 200, or be told a write succeeded that then
    failed to commit.
    """
    async with get_sessionmaker()() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
