"""Clinical documents show times in the organization's time zone, labelled (never bare UTC)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

DEFAULT_TIMEZONE = "Asia/Kolkata"
DATETIME_FORMAT = "%d %b %Y %H:%M %Z"  # 26 Nov 2026 09:30 IST


def zone(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(name or DEFAULT_TIMEZONE)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo(DEFAULT_TIMEZONE)


async def org_zone(session: AsyncSession, organization_id: uuid.UUID) -> ZoneInfo:
    from app.modules.organizations.models import Organization

    name = (
        await session.execute(select(Organization.timezone).where(Organization.id == organization_id))
    ).scalar_one_or_none()
    return zone(name)


def local(dt: datetime, tz: ZoneInfo) -> datetime:
    return dt.astimezone(tz)


def local_date(dt: datetime, tz: ZoneInfo) -> date:
    return dt.astimezone(tz).date()


def fmt(dt: datetime | None, tz: ZoneInfo) -> str:
    return dt.astimezone(tz).strftime(DATETIME_FORMAT) if dt else "not recorded"
