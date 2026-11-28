"""Entitlements: what an organization's plan allows, and how much of each limit it has used.

- ``can(org, feature)``: the plan includes the feature and the subscription is in good standing.
- ``within_limit(org, metric, adding)``: usage plus ``adding`` stays within the limit (none set = unlimited).
A lapsed subscription (cancelled, or a trial past its end) keeps every clinical record readable and every
document exportable: only new billable work (AI audio, new connections, extra seats) is refused.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any

from fastapi import Depends
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.models import AIUsageRecord
from app.core.config import get_settings
from app.core.db import utcnow
from app.core.deps import CurrentUser, TenantSession, get_current_user
from app.core.errors import AppError
from app.modules.billing.catalog import FEATURES, METRICS, MONTHLY_METRICS
from app.modules.billing.models import Plan, Subscription, UsageCounter
from app.modules.users.models import Role, User, UserRole

LAPSED = "Your subscription is not active. Existing records stay available; ask an administrator to renew."


class PlanRequired(AppError):
    status_code, code, title = 403, "plan_required", "Not included in your plan"


class LimitReached(AppError):
    status_code, code, title = 403, "limit_reached", "Plan limit reached"


@dataclass
class Entitlements:
    plan_key: str | None
    plan_name: str | None
    status: str
    in_good_standing: bool
    features: frozenset[str]
    limits: dict[str, int | None] = field(default_factory=dict)
    period_end: datetime | None = None

    def can(self, feature: str) -> bool:
        return self.in_good_standing and feature in self.features

    def limit(self, metric: str) -> int | None:
        return self.limits.get(metric)


def month_start(now: datetime | None = None) -> date:
    n = now or utcnow()
    return date(n.year, n.month, 1)


def _month_bounds(start: date) -> tuple[datetime, datetime]:
    begin = datetime(start.year, start.month, 1, tzinfo=UTC)
    nxt = datetime(start.year + (start.month == 12), start.month % 12 + 1, 1, tzinfo=UTC)
    return begin, nxt


async def subscription_of(session: AsyncSession, org_id: uuid.UUID) -> tuple[Subscription, Plan] | None:
    row = (
        await session.execute(
            select(Subscription, Plan)
            .join(Plan, Plan.id == Subscription.plan_id)
            .where(Subscription.organization_id == org_id)
            .order_by(Subscription.created_at.desc())
            .limit(1)
        )
    ).first()
    return (row[0], row[1]) if row else None


async def entitlements(session: AsyncSession, org_id: uuid.UUID) -> Entitlements:
    found = await subscription_of(session, org_id)
    if found is None:
        return Entitlements(None, None, "none", False, frozenset())
    sub, plan = found
    now = utcnow()
    expired = sub.status == "trialing" and sub.current_period_end is not None and sub.current_period_end < now
    good = sub.status in ("trialing", "active", "past_due") and not expired
    limits: dict[str, int | None] = {k: (int(v) if v is not None else None) for k, v in plan.limits.items()}
    limits.update({k: (int(v) if v is not None else None) for k, v in sub.limit_overrides.items()})
    return Entitlements(
        plan_key=plan.key,
        plan_name=plan.name,
        status="expired" if expired else sub.status,
        in_good_standing=good,
        features=frozenset(plan.features),
        limits=limits,
        period_end=sub.current_period_end,
    )


async def can(session: AsyncSession, org_id: uuid.UUID, feature: str) -> bool:
    return (await entitlements(session, org_id)).can(feature)


async def _role_count(session: AsyncSession, org_id: uuid.UUID, role_key: str | None) -> int:
    stmt = select(func.count(func.distinct(User.id))).where(
        User.organization_id == org_id,
        User.deleted_at.is_(None),
        User.status.in_(("active", "invited", "pending_verification")),
    )
    if role_key:
        stmt = (
            stmt.join(UserRole, UserRole.user_id == User.id)
            .join(Role, Role.id == UserRole.role_id)
            .where(Role.key == role_key)
        )
    return int((await session.execute(stmt)).scalar_one())


async def current_usage(
    session: AsyncSession, org_id: uuid.UUID, metric: str, period: date | None = None
) -> int:
    """Live value of a metric (this month for monthly metrics)."""
    if metric == "doctor_seats":
        return await _role_count(session, org_id, "doctor")
    if metric == "staff_seats":
        return await _role_count(session, org_id, None)
    if metric == "ehr_connections":
        from sqlalchemy import text

        return int(
            (
                await session.execute(
                    text("SELECT count(*) FROM ehr_connections WHERE organization_id = :o"), {"o": org_id}
                )
            ).scalar_one()
        )
    begin, end = _month_bounds(period or month_start())
    base = select(func.coalesce(func.sum(AIUsageRecord.input_units + AIUsageRecord.output_units), 0)).where(
        AIUsageRecord.organization_id == org_id,
        AIUsageRecord.created_at >= begin,
        AIUsageRecord.created_at < end,
        AIUsageRecord.outcome != "error",
    )
    if metric == "ai_audio_minutes":
        ms = (
            await session.execute(
                select(func.coalesce(func.sum(AIUsageRecord.input_units), 0)).where(
                    AIUsageRecord.organization_id == org_id,
                    AIUsageRecord.created_at >= begin,
                    AIUsageRecord.created_at < end,
                    AIUsageRecord.unit_type == "audio_ms",
                    AIUsageRecord.capability == "asr",
                    AIUsageRecord.outcome != "error",
                )
            )
        ).scalar_one()
        return int((int(ms) + 59_999) // 60_000)
    if metric == "ai_llm_tokens":
        return int((await session.execute(base.where(AIUsageRecord.unit_type == "tokens"))).scalar_one())
    raise ValueError(f"unknown metric {metric}")


async def within_limit(session: AsyncSession, org_id: uuid.UUID, metric: str, adding: int = 1) -> bool:
    ent = await entitlements(session, org_id)
    if not ent.in_good_standing:
        return False
    limit = ent.limit(metric)
    if limit is None:
        return True
    return await current_usage(session, org_id, metric) + adding <= limit


async def ensure_feature(session: AsyncSession, org_id: uuid.UUID, feature: str) -> None:
    ent = await entitlements(session, org_id)
    if not ent.in_good_standing:
        raise PlanRequired(
            LAPSED,
            extra={"feature": feature, "status": ent.status},
        )
    if feature not in ent.features:
        raise PlanRequired(
            f"{FEATURES.get(feature, feature)} is not included in the {ent.plan_name or 'current'} plan.",
            extra={"feature": feature, "plan": ent.plan_key},
        )


async def ensure_limit(session: AsyncSession, org_id: uuid.UUID, metric: str, adding: int = 1) -> None:
    ent = await entitlements(session, org_id)
    if not ent.in_good_standing:
        raise PlanRequired(
            LAPSED,
            extra={"metric": metric, "status": ent.status},
        )
    limit = ent.limit(metric)
    if limit is None:
        return
    used = await current_usage(session, org_id, metric)
    if used + adding > limit:
        label, unit = METRICS.get(metric, (metric, ""))
        raise LimitReached(
            f"{label}: the plan allows {limit} {unit} and {used} are used. Ask an administrator to upgrade.",
            extra={"metric": metric, "limit": limit, "used": used},
        )


def require_feature(feature: str) -> Callable[..., Coroutine[Any, Any, None]]:
    async def _check(user: Annotated[CurrentUser, Depends(get_current_user)], session: TenantSession) -> None:
        if user.organization_id is not None:
            await ensure_feature(session, user.org_id, feature)

    return _check


def require_quota(metric: str) -> Callable[..., Coroutine[Any, Any, None]]:
    """Starting billable work: monthly metrics are refused once used up; counts need room for one more."""

    async def _check(user: Annotated[CurrentUser, Depends(get_current_user)], session: TenantSession) -> None:
        if user.organization_id is None:
            return
        if metric not in MONTHLY_METRICS:
            await ensure_limit(session, user.org_id, metric, adding=1)
            return
        await ensure_limit(session, user.org_id, metric, adding=0)
        limit = (await entitlements(session, user.org_id)).limit(metric)
        if limit is not None and await current_usage(session, user.org_id, metric) >= limit:
            label, _ = METRICS[metric]
            raise LimitReached(
                f"{label}: this month's allowance is used up. Ask your administrator to upgrade.",
                extra={"metric": metric, "limit": limit},
            )

    return _check


async def start_subscription(
    session: AsyncSession, org_id: uuid.UUID, plan_key: str | None = None
) -> Subscription:
    """New organizations start on the configured sign-up plan as a trial (both are settings, not code)."""
    settings = get_settings()
    key = plan_key or settings.signup_plan
    plan = (
        await session.execute(select(Plan).where(Plan.key == key, Plan.is_active.is_(True)))
    ).scalar_one_or_none()
    if plan is None:
        raise AppError(f"The sign-up plan {key!r} is not configured.")
    now = utcnow()
    sub = Subscription(
        organization_id=org_id,
        plan_id=plan.id,
        status="trialing" if settings.trial_days > 0 else "active",
        current_period_start=now,
        current_period_end=now + timedelta(days=settings.trial_days) if settings.trial_days > 0 else None,
    )
    session.add(sub)
    await session.flush()
    return sub


async def aggregate(session: AsyncSession, org_id: uuid.UUID, period: date | None = None) -> dict[str, int]:
    """Write this period's usage into usage_counters (idempotent upsert) and return it."""
    period = period or month_start()
    values = {m: await current_usage(session, org_id, m, period) for m in METRICS}
    for metric, value in values.items():
        stmt = insert(UsageCounter).values(
            organization_id=org_id, period_start=period, metric=metric, value=value
        )
        await session.execute(
            stmt.on_conflict_do_update(
                index_elements=["organization_id", "period_start", "metric"],
                set_={"value": stmt.excluded.value, "updated_at": func.now()},
            )
        )
    return values
