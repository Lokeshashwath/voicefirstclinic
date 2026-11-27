"""Usage metering: one ai_usage_records row per provider attempt, with cost from ai_pricing."""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Literal

import structlog
from sqlalchemy import case, select
from sqlalchemy.exc import SQLAlchemyError

from app.ai.interfaces.common import Capability, Usage
from app.ai.models import AIPricing, AIUsageRecord
from app.core.db import utcnow

if TYPE_CHECKING:
    from app.ai.service import AICallContext

log = structlog.get_logger(__name__)


async def _price(
    ctx: AICallContext, provider: str, model: str | None, capability: Capability, unit_type: str
) -> tuple[Decimal, str] | None:
    if ctx.session is None:
        return None
    stmt = (
        select(AIPricing.price_per_unit, AIPricing.currency)
        .where(
            AIPricing.provider == provider,
            AIPricing.capability == capability.value,
            AIPricing.unit_type == unit_type,
            AIPricing.model.in_([model or "*", "*"]),
            AIPricing.effective_from <= utcnow(),
        )
        .order_by(case((AIPricing.model == "*", 1), else_=0), AIPricing.effective_from.desc())
        .limit(1)
    )
    row = (await ctx.session.execute(stmt)).first()
    return (row[0], row[1]) if row else None


async def record_usage(
    ctx: AICallContext,
    *,
    capability: Capability,
    provider: str,
    model: str | None,
    usage: Usage | None,
    latency_ms: int,
    is_mock: bool,
    outcome: Literal["success", "error", "fallback_success"],
    fallback_from: str | None,
) -> None:
    if ctx.session is None:
        return
    usage = usage or Usage()
    try:
        # Savepoint: a metering failure must not abort the caller's clinical transaction.
        async with ctx.session.begin_nested():
            price = await _price(ctx, provider, model, capability, usage.unit_type)
            cost = (Decimal(usage.input_units + usage.output_units) * price[0]) if price else None
            ctx.session.add(
                AIUsageRecord(
                    organization_id=ctx.organization_id,
                    user_id=ctx.user_id,
                    capability=capability.value,
                    task=ctx.task,
                    provider=provider,
                    model=model,
                    language=ctx.language,
                    input_units=usage.input_units,
                    output_units=usage.output_units,
                    unit_type=usage.unit_type,
                    latency_ms=latency_ms,
                    estimated_cost=cost,
                    currency=price[1] if price else None,
                    is_mock=is_mock,
                    fallback_from=fallback_from,
                    outcome=outcome,
                    resource_type=ctx.resource_type,
                    resource_id=ctx.resource_id,
                )
            )
    except SQLAlchemyError as exc:  # metering must never break a clinical workflow
        log.error("ai_usage_record_failed", capability=capability.value, error_type=type(exc).__name__)
