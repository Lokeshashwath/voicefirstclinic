"""Department membership, for department filters in lists (Phase 6.2).

A person belongs to a department through their doctor profile or a department-scoped role row. Both tables
are tenant-scoped, and callers also filter by organization.
"""

from __future__ import annotations

import uuid

from sqlalchemy import ColumnElement, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from app.modules.users.models import Doctor, UserRole


def member_of(user_column: InstrumentedAttribute[uuid.UUID], department_id: uuid.UUID) -> ColumnElement[bool]:
    """SQL condition: the user in ``user_column`` belongs to ``department_id``."""
    doctors = select(Doctor.user_id).where(Doctor.department_id == department_id)
    roles = select(UserRole.user_id).where(UserRole.department_id == department_id)
    return or_(user_column.in_(doctors), user_column.in_(roles))


async def department_of(session: AsyncSession, user_id: uuid.UUID) -> uuid.UUID | None:
    """The user's department: the doctor profile's, else the first department-scoped role's."""
    dept = (
        await session.execute(select(Doctor.department_id).where(Doctor.user_id == user_id))
    ).scalar_one_or_none()
    if dept is not None:
        return dept
    return (
        await session.execute(
            select(UserRole.department_id)
            .where(UserRole.user_id == user_id, UserRole.department_id.is_not(None))
            .order_by(UserRole.department_id)
            .limit(1)
        )
    ).scalar_one_or_none()
