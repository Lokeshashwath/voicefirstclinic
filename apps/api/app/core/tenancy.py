"""Tenant-scoped repository base (layer 1 of tenant isolation; RLS is layer 2)."""

from __future__ import annotations

import uuid
from typing import Any, Generic, TypeVar, cast

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import Base

M = TypeVar("M", bound=Base)


class TenantRepository(Generic[M]):
    """Always filters by organization_id and excludes soft-deleted rows."""

    model: type[M]

    def __init__(self, session: AsyncSession, organization_id: uuid.UUID) -> None:
        self.session = session
        self.organization_id = organization_id

    def query(self, *, include_deleted: bool = False) -> Select[Any]:
        model: Any = self.model
        stmt = select(self.model).where(model.organization_id == self.organization_id)
        if not include_deleted and hasattr(model, "deleted_at"):
            stmt = stmt.where(model.deleted_at.is_(None))
        return stmt

    async def get(self, obj_id: uuid.UUID, *, for_update: bool = False) -> M | None:
        model: Any = self.model
        stmt = self.query().where(model.id == obj_id)
        if for_update:
            stmt = stmt.with_for_update()
        return cast(M | None, (await self.session.execute(stmt)).scalar_one_or_none())

    def add(self, obj: M) -> M:
        model: Any = obj
        if getattr(model, "organization_id", None) not in (None, self.organization_id):
            raise ValueError("Refusing to write a row for another organization")
        model.organization_id = self.organization_id
        self.session.add(obj)
        return obj
