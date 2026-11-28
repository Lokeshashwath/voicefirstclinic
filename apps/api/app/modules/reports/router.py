"""Organization reports and AI provider settings. Reports count events; they never show clinical content."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Float, and_, cast, delete, func, select, text

from app.ai.interfaces.common import Capability
from app.ai.models import AIProviderSetting, AIUsageRecord
from app.ai.registry import available_adapters
from app.core.config import get_settings
from app.core.db import utcnow
from app.core.deps import CurrentUser, TenantSession, require
from app.core.errors import AppError
from app.core.languages import LANGUAGE_CODES
from app.modules.audit.service import audit
from app.modules.billing.service import require_feature
from app.modules.consultations.models import Consultation
from app.modules.discharge.models import DischargeSummary
from app.modules.organizations.models import Department
from app.modules.prescriptions.models import Prescription
from app.modules.scribe.models import ClinicalNote
from app.modules.translation.models import Translation
from app.modules.users.models import User, UserRole

router = APIRouter(tags=["reports"])
OrgManager = Annotated[CurrentUser, Depends(require("org:manage"))]


# --- AI provider settings -----------------------------------------------------------------------------


class ProviderSettingIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    capability: str
    language_or_task: str = Field(default="*", max_length=60, pattern=r"^(\*|[a-z][a-z0-9_]{0,59})$")
    provider: str = Field(min_length=2, max_length=40)
    model: str | None = Field(default=None, max_length=80)


class ProviderSettingOut(ProviderSettingIn):
    id: uuid.UUID
    is_active: bool


class ProviderOptions(BaseModel):
    settings: list[ProviderSettingOut]
    approved: dict[str, list[str]]  # capability -> providers an organization may choose


def approved_providers() -> dict[str, list[str]]:
    s = get_settings()
    pairs = {tuple(p.strip().split(":", 1)) for p in s.ai_override_approved.split(",") if ":" in p}
    out: dict[str, list[str]] = {}
    for cap in Capability:
        names = [n for n in available_adapters(cap) if (cap.value, n) in pairs]
        if s.ai_allow_mock and not s.is_production and "mock" in available_adapters(cap):
            names.append("mock")
        out[cap.value] = sorted(set(names))
    return out


async def _settings(session: TenantSession, org_id: uuid.UUID) -> list[ProviderSettingOut]:
    rows = (
        await session.execute(
            select(AIProviderSetting)
            .where(AIProviderSetting.organization_id == org_id)
            .order_by(AIProviderSetting.capability, AIProviderSetting.language_or_task)
        )
    ).scalars()
    return [
        ProviderSettingOut(
            id=r.id,
            capability=r.capability,
            language_or_task=r.language_or_task,
            provider=r.provider,
            model=r.model,
            is_active=r.is_active,
        )
        for r in rows
    ]


@router.get("/admin/ai-providers", response_model=ProviderOptions)
async def get_ai_providers(user: OrgManager, session: TenantSession) -> ProviderOptions:
    return ProviderOptions(settings=await _settings(session, user.org_id), approved=approved_providers())


class ProviderSettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    settings: list[ProviderSettingIn] = Field(max_length=100)


@router.put(
    "/admin/ai-providers",
    response_model=ProviderOptions,
    dependencies=[Depends(require_feature("ai_provider_overrides"))],
)
async def put_ai_providers(
    data: ProviderSettingsIn, request: Request, user: OrgManager, session: TenantSession
) -> ProviderOptions:
    approved = approved_providers()
    seen: set[tuple[str, str]] = set()
    for s in data.settings:
        if s.capability not in approved:
            raise AppError(f"Unknown capability {s.capability!r}.")
        if s.provider not in approved[s.capability]:
            raise AppError(
                f"{s.provider!r} is not an approved provider for {s.capability}. Approved: "
                f"{', '.join(approved[s.capability]) or 'none'} (providers must pass the evaluation first)."
            )
        if s.capability in ("asr", "mt", "tts", "langid") and s.language_or_task not in (
            "*",
            *LANGUAGE_CODES,
        ):
            raise AppError(f"{s.language_or_task!r} is not a supported language code.")
        key = (s.capability, s.language_or_task)
        if key in seen:
            raise AppError(f"Duplicate setting for {s.capability} / {s.language_or_task}.")
        seen.add(key)
    await session.execute(delete(AIProviderSetting).where(AIProviderSetting.organization_id == user.org_id))
    for s in data.settings:
        session.add(AIProviderSetting(organization_id=user.org_id, created_by=user.id, **s.model_dump()))
    await session.flush()
    await audit(
        session,
        action="ai.provider_settings_update",
        request=request,
        organization_id=user.org_id,
        actor_user_id=user.id,
        metadata={"settings": [f"{s.capability}/{s.language_or_task}:{s.provider}" for s in data.settings]},
    )
    return ProviderOptions(settings=await _settings(session, user.org_id), approved=approved)


# --- reports ---------------------------------------------------------------------------------------------


class DoctorRow(BaseModel):
    user_id: uuid.UUID
    name: str
    department: str | None
    consultations: int
    notes_approved: int
    prescriptions_signed: int


class TurnaroundRow(BaseModel):
    document: str
    approved: int
    median_minutes: float | None
    p90_minutes: float | None


class AIUsageRow(BaseModel):
    capability: str
    provider: str
    calls: int
    errors: int
    units: int
    unit_type: str
    estimated_cost: Decimal | None
    currency: str | None
    mock_calls: int


class TranslationQuality(BaseModel):
    translations: int
    with_warnings: int
    low_confidence: int
    corrected: int
    warning_rate: float | None


class SyncHealth(BaseModel):
    by_status: dict[str, int]


class ReportOut(BaseModel):
    since: datetime
    until: datetime
    department_id: uuid.UUID | None
    doctors: list[DoctorRow]
    turnaround: list[TurnaroundRow]
    ai_usage: list[AIUsageRow]
    translation: TranslationQuality
    sync: SyncHealth


async def _turnaround(
    session: TenantSession, model: Any, org_id: uuid.UUID, since: datetime, until: datetime, label: str
) -> TurnaroundRow:
    minutes = func.extract("epoch", model.approved_at - model.created_at) / 60.0
    row = (
        await session.execute(
            select(
                func.count(),
                func.percentile_cont(0.5).within_group(cast(minutes, Float)),
                func.percentile_cont(0.9).within_group(cast(minutes, Float)),
            ).where(
                model.organization_id == org_id,
                model.approved_at.is_not(None),
                model.approved_at >= since,
                model.approved_at < until,
            )
        )
    ).one()
    return TurnaroundRow(
        document=label,
        approved=int(row[0]),
        median_minutes=round(float(row[1]), 1) if row[1] is not None else None,
        p90_minutes=round(float(row[2]), 1) if row[2] is not None else None,
    )


@router.get("/reports/summary", response_model=ReportOut, dependencies=[Depends(require_feature("reports"))])
async def report_summary(
    request: Request,
    user: OrgManager,
    session: TenantSession,
    since: datetime | None = None,
    until: datetime | None = None,
    department_id: Annotated[uuid.UUID | None, Query()] = None,
) -> ReportOut:
    until = until or utcnow()
    since = since or until - timedelta(days=30)
    if since >= until or until - since > timedelta(days=366):
        raise AppError("Choose a period of up to one year.")
    org = user.org_id

    dept_id = (
        select(UserRole.department_id)
        .where(UserRole.user_id == User.id, UserRole.department_id.is_not(None))
        .limit(1)
        .correlate(User)
        .scalar_subquery()
    )
    doctors_q = (
        select(User.id, User.full_name, dept_id.label("dept_id"), func.count(func.distinct(Consultation.id)))
        .join(
            Consultation,
            and_(
                Consultation.doctor_user_id == User.id,
                Consultation.organization_id == org,
                Consultation.created_at >= since,
                Consultation.created_at < until,
            ),
        )
        .where(User.organization_id == org)
        .group_by(User.id, User.full_name)
    )
    if department_id:
        doctors_q = doctors_q.where(dept_id == department_id)
    doctor_rows = (await session.execute(doctors_q)).all()
    dept_names = dict(
        (
            await session.execute(
                select(Department.id, Department.name).where(Department.organization_id == org)
            )
        ).all()
    )

    async def count_by_user(model: Any, col: Any) -> dict[uuid.UUID, int]:
        rows = (
            await session.execute(
                select(col, func.count())
                .where(model.organization_id == org, model.approved_at >= since, model.approved_at < until)
                .group_by(col)
            )
        ).all()
        return {r[0]: int(r[1]) for r in rows if r[0] is not None}

    notes = await count_by_user(ClinicalNote, ClinicalNote.approved_by)
    rxs = await count_by_user(Prescription, Prescription.signed_by)
    doctors = [
        DoctorRow(
            user_id=uid,
            name=name,
            department=dept_names.get(dept) if dept else None,
            consultations=int(n),
            notes_approved=notes.get(uid, 0),
            prescriptions_signed=rxs.get(uid, 0),
        )
        for uid, name, dept, n in doctor_rows
    ]
    turnaround = [
        await _turnaround(session, ClinicalNote, org, since, until, "clinical_note"),
        await _turnaround(session, Prescription, org, since, until, "prescription"),
        await _turnaround(session, DischargeSummary, org, since, until, "discharge_summary"),
    ]
    usage_rows = (
        await session.execute(
            select(
                AIUsageRecord.capability,
                AIUsageRecord.provider,
                func.count(),
                func.count().filter(AIUsageRecord.outcome == "error"),
                func.coalesce(func.sum(AIUsageRecord.input_units + AIUsageRecord.output_units), 0),
                func.max(AIUsageRecord.unit_type),
                func.sum(AIUsageRecord.estimated_cost),
                func.max(AIUsageRecord.currency),
                func.count().filter(AIUsageRecord.is_mock.is_(True)),
            )
            .where(
                AIUsageRecord.organization_id == org,
                AIUsageRecord.created_at >= since,
                AIUsageRecord.created_at < until,
            )
            .group_by(AIUsageRecord.capability, AIUsageRecord.provider)
            .order_by(AIUsageRecord.capability)
        )
    ).all()
    tr = (
        await session.execute(
            select(
                func.count(),
                func.count().filter(func.jsonb_array_length(Translation.warnings) > 0),
                func.count().filter(Translation.confidence_band == "low"),
                func.count().filter(Translation.corrected_text.is_not(None)),
            ).where(
                Translation.organization_id == org,
                Translation.created_at >= since,
                Translation.created_at < until,
            )
        )
    ).one()
    sync_rows = (
        await session.execute(
            text(
                "SELECT status, count(*) FROM synchronization_jobs WHERE organization_id = :o "
                "AND created_at >= :s AND created_at < :u GROUP BY status"
            ),
            {"o": org, "s": since, "u": until},
        )
    ).all()
    await audit(session, action="report.read", request=request, organization_id=org, actor_user_id=user.id)
    return ReportOut(
        since=since,
        until=until,
        department_id=department_id,
        doctors=doctors,
        turnaround=turnaround,
        ai_usage=[
            AIUsageRow(
                capability=c,
                provider=p,
                calls=int(n),
                errors=int(e),
                units=int(u),
                unit_type=str(ut or ""),
                estimated_cost=cost,
                currency=cur,
                mock_calls=int(m),
            )
            for c, p, n, e, u, ut, cost, cur, m in usage_rows
        ],
        translation=TranslationQuality(
            translations=int(tr[0]),
            with_warnings=int(tr[1]),
            low_confidence=int(tr[2]),
            corrected=int(tr[3]),
            warning_rate=round(int(tr[1]) / int(tr[0]), 3) if tr[0] else None,
        ),
        sync=SyncHealth(by_status={str(s): int(n) for s, n in sync_rows}),
    )
