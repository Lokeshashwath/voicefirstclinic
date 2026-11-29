"""Subscription, entitlements and usage for an organization; plan and subscription admin for super admins."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session, set_tenant, use_platform_role, utcnow
from app.core.deps import CurrentUser, CurrentUserDep, TenantSession, require
from app.core.errors import AppError, Forbidden, NotFound
from app.modules.audit.service import audit
from app.modules.billing import service
from app.modules.billing.catalog import FEATURES, METRICS, MONTHLY_METRICS
from app.modules.billing.models import Plan, Subscription
from app.modules.billing.providers import InvoiceDraft, InvoiceLine, provider_for
from app.modules.organizations.models import Organization

router = APIRouter(prefix="/billing", tags=["billing"])
admin = APIRouter(prefix="/admin", tags=["platform admin"])
BillingManager = Annotated[CurrentUser, Depends(require("billing:manage"))]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PlanOut(BaseModel):
    id: uuid.UUID
    key: str
    name: str
    features: list[str]
    limits: dict[str, int | None]
    price_amount: Decimal | None
    currency: str
    billing_interval: str
    is_active: bool


class UsageItem(BaseModel):
    metric: str
    label: str
    unit: str
    used: int
    limit: int | None
    monthly: bool


class EntitlementsOut(BaseModel):
    plan_key: str | None
    plan_name: str | None
    status: str
    in_good_standing: bool
    period_end: datetime | None
    features: dict[str, bool]


class UsageOut(BaseModel):
    period_start: date
    plan: EntitlementsOut
    usage: list[UsageItem]


def _plan_out(p: Plan) -> PlanOut:
    return PlanOut(
        id=p.id,
        key=p.key,
        name=p.name,
        features=list(p.features),
        limits=dict(p.limits),
        price_amount=p.price_amount,
        currency=p.currency,
        billing_interval=p.billing_interval,
        is_active=p.is_active,
    )


def _ent_out(ent: service.Entitlements) -> EntitlementsOut:
    return EntitlementsOut(
        plan_key=ent.plan_key,
        plan_name=ent.plan_name,
        status=ent.status,
        in_good_standing=ent.in_good_standing,
        period_end=ent.period_end,
        features={f: ent.can(f) for f in FEATURES},
    )


@router.get("/entitlements", response_model=EntitlementsOut)
async def my_entitlements(user: CurrentUserDep, session: TenantSession) -> EntitlementsOut:
    """For every signed-in user: the UI hides what the plan does not include."""
    if user.organization_id is None:
        return EntitlementsOut(
            plan_key=None,
            plan_name=None,
            status="platform",
            in_good_standing=True,
            period_end=None,
            features={f: True for f in FEATURES},
        )
    return _ent_out(await service.entitlements(session, user.org_id))


async def _usage(session: Any, org_id: uuid.UUID) -> UsageOut:
    ent = await service.entitlements(session, org_id)
    values = await service.aggregate(session, org_id)
    return UsageOut(
        period_start=service.month_start(),
        plan=_ent_out(ent),
        usage=[
            UsageItem(
                metric=m,
                label=label,
                unit=unit,
                used=values[m],
                limit=ent.limit(m),
                monthly=m in MONTHLY_METRICS,
            )
            for m, (label, unit) in METRICS.items()
        ],
    )


@router.get("/usage", response_model=UsageOut)
async def usage(user: BillingManager, session: TenantSession) -> UsageOut:
    assert user.organization_id is not None
    return await _usage(session, user.org_id)


@router.get("/plans", response_model=list[PlanOut])
async def plans(user: BillingManager, session: TenantSession) -> list[PlanOut]:
    del user
    rows = (
        await session.execute(select(Plan).where(Plan.is_active.is_(True)).order_by(Plan.sort_order))
    ).scalars()
    return [_plan_out(p) for p in rows]


# --- super admin ---------------------------------------------------------------------------------------


async def require_super_admin(user: CurrentUserDep) -> CurrentUser:
    """Platform staff only (no organization). Every action is audited."""
    if not user.is_super_admin or user.organization_id is not None:
        raise Forbidden()
    return user


SuperAdmin = Annotated[CurrentUser, Depends(require_super_admin)]


async def get_platform_session(
    _user: SuperAdmin, session: Annotated[AsyncSession, Depends(get_session, scope="function")]
) -> AsyncIterator[AsyncSession]:
    """The request session, switched to the platform DB role once the caller is known to be a super admin.

    That role reaches plans, subscriptions, organizations, usage, sessions and the audit log only (migration
    0013); any query on a clinical table fails with "permission denied" instead of returning data.
    """
    await use_platform_role(session)
    yield session


DbSession = Annotated[AsyncSession, Depends(get_platform_session, scope="function")]  # no tenant bound


class PlanIn(Strict):
    key: str = Field(pattern=r"^[a-z][a-z0-9_]{1,39}$")
    name: str = Field(min_length=2, max_length=120)
    features: list[str]
    limits: dict[str, int | None] = Field(default_factory=dict)
    price_amount: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)
    currency: str = Field(default="INR", pattern=r"^[A-Z]{3}$")
    billing_interval: Literal["month", "year"] = "month"
    is_active: bool = True


class PlanPatch(Strict):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    features: list[str] | None = None
    limits: dict[str, int | None] | None = None
    price_amount: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    billing_interval: Literal["month", "year"] | None = None
    is_active: bool | None = None


def _check_plan(features: list[str] | None, limits: dict[str, int | None] | None) -> None:
    unknown = sorted(set(features or []) - set(FEATURES))
    if unknown:
        raise AppError(f"Unknown features: {', '.join(unknown)}")
    bad = sorted(k for k, v in (limits or {}).items() if k not in METRICS or (v is not None and v < 0))
    if bad:
        raise AppError(f"Unknown or negative limits: {', '.join(bad)}")


@admin.get("/plans", response_model=list[PlanOut])
async def admin_plans(user: SuperAdmin, session: DbSession) -> list[PlanOut]:
    del user
    return [_plan_out(p) for p in (await session.execute(select(Plan).order_by(Plan.sort_order))).scalars()]


@admin.post("/plans", response_model=PlanOut, status_code=201)
async def admin_create_plan(data: PlanIn, request: Request, user: SuperAdmin, session: DbSession) -> PlanOut:
    _check_plan(data.features, data.limits)
    if (await session.execute(select(Plan.id).where(Plan.key == data.key))).first():
        raise AppError("A plan with this key exists.")
    plan = Plan(**data.model_dump())
    session.add(plan)
    await session.flush()
    await audit(
        session,
        action="platform.plan_create",
        request=request,
        actor_user_id=user.id,
        resource_type="plan",
        resource_id=plan.id,
    )
    return _plan_out(plan)


@admin.patch("/plans/{plan_id}", response_model=PlanOut)
async def admin_update_plan(
    plan_id: uuid.UUID, data: PlanPatch, request: Request, user: SuperAdmin, session: DbSession
) -> PlanOut:
    plan = await session.get(Plan, plan_id)
    if plan is None:
        raise NotFound("Plan not found")
    changes = data.model_dump(exclude_unset=True)
    _check_plan(changes.get("features"), changes.get("limits"))
    for k, v in changes.items():
        setattr(plan, k, v)
    await session.flush()
    await audit(
        session,
        action="platform.plan_update",
        request=request,
        actor_user_id=user.id,
        resource_type="plan",
        resource_id=plan.id,
        metadata={"fields": sorted(changes)},
    )
    return _plan_out(plan)


class OrgRow(BaseModel):
    id: uuid.UUID
    name: str
    operating_mode: str
    created_at: datetime
    plan_key: str | None
    status: str


@admin.get("/organizations", response_model=list[OrgRow])
async def admin_orgs(user: SuperAdmin, session: DbSession) -> list[OrgRow]:
    del user
    out = []
    for org in (
        await session.execute(select(Organization).order_by(Organization.created_at.desc()).limit(500))
    ).scalars():
        await set_tenant(session, org.id)
        ent = await service.entitlements(session, org.id)
        out.append(
            OrgRow(
                id=org.id,
                name=org.name,
                operating_mode=org.operating_mode,
                created_at=org.created_at,
                plan_key=ent.plan_key,
                status=ent.status,
            )
        )
    await set_tenant(session, None)
    return out


class SubscriptionIn(Strict):
    plan_key: str
    status: Literal["trialing", "active", "past_due", "cancelled"] = "active"
    current_period_end: datetime | None = None
    limit_overrides: dict[str, int | None] = Field(default_factory=dict)


@admin.put("/organizations/{org_id}/subscription", response_model=EntitlementsOut)
async def admin_set_subscription(
    org_id: uuid.UUID, data: SubscriptionIn, request: Request, user: SuperAdmin, session: DbSession
) -> EntitlementsOut:
    _check_plan(None, data.limit_overrides)
    plan = (await session.execute(select(Plan).where(Plan.key == data.plan_key))).scalar_one_or_none()
    if plan is None or await session.get(Organization, org_id) is None:
        raise NotFound("Plan or organization not found")
    await set_tenant(session, org_id)
    found = await service.subscription_of(session, org_id)
    if found is None:
        sub = Subscription(organization_id=org_id, plan_id=plan.id, current_period_start=utcnow())
        session.add(sub)
    else:
        sub = found[0]
    sub.plan_id, sub.status = plan.id, data.status
    sub.current_period_end, sub.limit_overrides = data.current_period_end, data.limit_overrides
    await session.flush()
    await audit(
        session,
        action="platform.subscription_set",
        request=request,
        organization_id=org_id,
        actor_user_id=user.id,
        resource_type="subscription",
        resource_id=sub.id,
        metadata={"plan": plan.key, "status": data.status},
    )
    return _ent_out(await service.entitlements(session, org_id))


class InvoiceLineOut(BaseModel):
    description: str
    quantity: Decimal
    unit_amount: Decimal | None
    amount: Decimal | None


class InvoiceOut(BaseModel):
    organization_name: str
    period_start: date
    period_end: date
    currency: str
    provider: str
    lines: list[InvoiceLineOut]
    total: Decimal | None
    note: str


@admin.get("/organizations/{org_id}/invoice-preview", response_model=InvoiceOut)
async def admin_invoice_preview(org_id: uuid.UUID, user: SuperAdmin, session: DbSession) -> InvoiceOut:
    del user
    org = await session.get(Organization, org_id)
    if org is None:
        raise NotFound("Organization not found")
    await set_tenant(session, org_id)
    found = await service.subscription_of(session, org_id)
    if found is None:
        raise NotFound("No subscription")
    sub, plan = found
    start = service.month_start()
    end = date(start.year + (start.month == 12), start.month % 12 + 1, 1)
    draft = InvoiceDraft(
        organization_name=org.name,
        period_start=start,
        period_end=end,
        currency=plan.currency,
        provider=sub.billing_provider,
        lines=[
            InvoiceLine(
                f"{plan.name} plan ({plan.billing_interval})", Decimal(1), plan.price_amount, plan.currency
            )
        ],
        note="",
    )
    out = await provider_for(sub.billing_provider).prepare_invoice(draft)
    return InvoiceOut(
        organization_name=out.organization_name,
        period_start=out.period_start,
        period_end=out.period_end,
        currency=out.currency,
        provider=out.provider,
        total=out.total,
        note=out.note,
        lines=[
            InvoiceLineOut(
                description=x.description, quantity=x.quantity, unit_amount=x.unit_amount, amount=x.amount
            )
            for x in out.lines
        ],
    )


class SuspendIn(Strict):
    reason: str = Field(min_length=5, max_length=300)


@admin.post("/organizations/{org_id}/suspend", response_model=OrgRow)
async def admin_suspend(
    org_id: uuid.UUID, data: SuspendIn, request: Request, user: SuperAdmin, session: DbSession
) -> OrgRow:
    """Suspend a tenant: every user is signed out and sign-in is refused. Data is kept; nothing is deleted."""
    org = await session.get(Organization, org_id)
    if org is None:
        raise NotFound("Organization not found")
    org.status = "suspended"
    from app.modules.auth.service import revoke_all_sessions
    from app.modules.users.models import User

    for uid in (await session.execute(select(User.id).where(User.organization_id == org_id))).scalars():
        await revoke_all_sessions(session, uid, "org_suspended")
    await audit(
        session,
        action="platform.org_suspend",
        request=request,
        organization_id=org_id,
        actor_user_id=user.id,
        resource_type="organization",
        resource_id=org_id,
        metadata={"reason": data.reason},
    )
    await set_tenant(session, org_id)
    ent = await service.entitlements(session, org_id)
    return OrgRow(
        id=org.id,
        name=org.name,
        operating_mode=org.operating_mode,
        created_at=org.created_at,
        plan_key=ent.plan_key,
        status="suspended",
    )


@admin.post("/organizations/{org_id}/reactivate", response_model=OrgRow)
async def admin_reactivate(
    org_id: uuid.UUID, request: Request, user: SuperAdmin, session: DbSession
) -> OrgRow:
    org = await session.get(Organization, org_id)
    if org is None:
        raise NotFound("Organization not found")
    org.status = "active"
    await audit(
        session,
        action="platform.org_reactivate",
        request=request,
        organization_id=org_id,
        actor_user_id=user.id,
        resource_type="organization",
        resource_id=org_id,
    )
    await set_tenant(session, org_id)
    ent = await service.entitlements(session, org_id)
    return OrgRow(
        id=org.id,
        name=org.name,
        operating_mode=org.operating_mode,
        created_at=org.created_at,
        plan_key=ent.plan_key,
        status=ent.status,
    )
