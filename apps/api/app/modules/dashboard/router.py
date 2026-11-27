"""Dashboard widgets. Widgets for features not yet built say so instead of showing fake numbers."""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import func, select

from app.ai.models import AIUsageRecord
from app.core.deps import CurrentUserDep, TenantSession
from app.modules.organizations.models import Organization
from app.modules.patients.models import Patient

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


class Widget(BaseModel):
    key: str
    label: str
    value: int | None
    available: bool
    available_from_phase: int | None = None
    unit: Literal["count", "requests"] = "count"


class DashboardSummary(BaseModel):
    widgets: list[Widget]
    generated_at: datetime


def _pending(key: str, label: str, phase: int) -> Widget:
    return Widget(key=key, label=label, value=None, available=False, available_from_phase=phase)


@router.get("/summary", response_model=DashboardSummary)
async def summary(user: CurrentUserDep, session: TenantSession) -> DashboardSummary:
    org = await session.get(Organization, user.org_id)
    tz = ZoneInfo(org.timezone if org else "Asia/Kolkata")
    start_local = datetime.combine(datetime.now(tz).date(), time.min, tzinfo=tz)
    start_today = start_local.astimezone(UTC)
    month_start = start_local.replace(day=1).astimezone(UTC)

    widgets: list[Widget] = []
    if user.has("patient:read"):
        base = (
            select(func.count())
            .select_from(Patient)
            .where(Patient.organization_id == user.org_id, Patient.deleted_at.is_(None))
        )
        total = (await session.execute(base)).scalar_one()
        today = (await session.execute(base.where(Patient.created_at >= start_today))).scalar_one()
        widgets += [
            Widget(key="total_patients", label="Total patients", value=total, available=True),
            Widget(key="patients_today", label="Patients registered today", value=today, available=True),
        ]
    ai_requests = (
        await session.execute(
            select(func.count())
            .select_from(AIUsageRecord)
            .where(
                AIUsageRecord.organization_id == user.org_id,
                AIUsageRecord.created_at >= month_start,
                AIUsageRecord.created_at < month_start + timedelta(days=32),
            )
        )
    ).scalar_one()
    widgets += [
        _pending("consultations_today", "Today's consultations", 3),
        _pending("consultations_completed", "Completed consultations", 3),
        _pending("pending_approvals", "Pending clinical approvals", 3),
        _pending("prescriptions_generated", "Generated prescriptions", 4),
        _pending("discharge_generated", "Generated discharge summaries", 4),
        Widget(
            key="ai_requests_month",
            label="AI requests this month",
            value=ai_requests,
            available=True,
            unit="requests",
        ),
    ]
    return DashboardSummary(widgets=widgets, generated_at=datetime.now(UTC))
