"""The single entry point application code uses to call AI capabilities.

    result = await ai.call(Capability.MT, key="kn-en", ctx=ctx,
                           op=lambda p: p.translate(text, "kn", "en", None))

It resolves the provider chain for the capability/key, applies fallback on transient
errors only, stamps latency and fallback info into ``result.meta`` and writes an
``ai_usage_records`` row for every attempt.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal, TypeVar

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.interfaces.common import Capability, ProviderError, ProviderMeta, ProviderResult
from app.ai.interfaces.speech import ASRPartial
from app.ai.metering import record_usage
from app.ai.models import AIProviderSetting
from app.ai.registry import available_adapters, get_provider, get_routing

log = structlog.get_logger(__name__)

R = TypeVar("R", bound=ProviderResult)


@dataclass
class AICallContext:
    organization_id: uuid.UUID
    user_id: uuid.UUID | None = None
    session: AsyncSession | None = None  # tenant-bound session used for metering
    task: str | None = None
    language: str | None = None
    resource_type: str | None = None
    resource_id: uuid.UUID | None = None


async def _org_override(ctx: AICallContext, capability: Capability, key: str | None) -> str | None:
    """The organization's own provider choice for this capability and key ("*" applies to all keys)."""
    if ctx.session is None:
        return None
    rows = (
        await ctx.session.execute(
            select(AIProviderSetting.language_or_task, AIProviderSetting.provider).where(
                AIProviderSetting.organization_id == ctx.organization_id,
                AIProviderSetting.capability == capability.value,
                AIProviderSetting.is_active.is_(True),
                AIProviderSetting.language_or_task.in_([(key or "").lower(), "*"]),
            )
        )
    ).all()
    chosen = dict(rows)
    return chosen.get((key or "").lower()) or chosen.get("*")


async def call(
    capability: Capability,
    op: Callable[[Any], Awaitable[R]],
    *,
    ctx: AICallContext,
    key: str | None = None,
) -> R:
    chain = get_routing().routes[capability].chain(key)
    override = await _org_override(ctx, capability, key)
    if override and override in available_adapters(capability):
        chain = [override, *[c for c in chain if c != override]]
    failed_primary: str | None = None
    for index, name in enumerate(chain):
        provider = get_provider(capability, name)
        started = time.perf_counter()
        try:
            result = await op(provider)
        except ProviderError as exc:
            latency = int((time.perf_counter() - started) * 1000)
            log.warning(
                "ai_provider_error",
                capability=capability.value,
                provider=name,
                kind=exc.kind,
                latency_ms=latency,
            )
            await record_usage(
                ctx,
                capability=capability,
                provider=name,
                model=None,
                usage=None,
                latency_ms=latency,
                is_mock=bool(getattr(provider, "is_mock", False)),
                outcome="error",
                fallback_from=failed_primary,
            )
            if not exc.retryable or index == len(chain) - 1:
                raise
            failed_primary = failed_primary or name
            continue
        latency = int((time.perf_counter() - started) * 1000)
        result.meta = result.meta.model_copy(update={"latency_ms": latency, "fallback_from": failed_primary})
        await record_usage(
            ctx,
            capability=capability,
            provider=name,
            model=result.meta.model,
            usage=result.usage,
            latency_ms=latency,
            is_mock=result.meta.is_mock,
            outcome="fallback_success" if failed_primary else "success",
            fallback_from=failed_primary,
        )
        return result
    raise ProviderError("unsupported", f"No provider configured for {capability.value}", provider="none")


async def _primary(capability: Capability, ctx: AICallContext, key: str | None) -> str:
    chain = get_routing().routes[capability].chain(key)
    override = await _org_override(ctx, capability, key)
    if override and override in available_adapters(capability):
        return override
    return chain[0]


async def can_stream(capability: Capability, *, ctx: AICallContext, key: str | None = None) -> bool:
    """Whether the provider that would serve this call streams (live partial results)."""
    provider = get_provider(capability, await _primary(capability, ctx, key))
    return bool(getattr(provider, "capabilities", None) and provider.capabilities.streaming)


async def stream(
    capability: Capability,
    op: Callable[[Any], AsyncIterator[ASRPartial]],
    *,
    ctx: AICallContext,
    key: str | None = None,
) -> AsyncIterator[ASRPartial]:
    """Streamed counterpart of :func:`call`, for live speech recognition.

    No mid-stream fallback: the caller keeps the audio and falls back to :func:`call`.
    One ``ai_usage_records``
    row per stream, with the usage from the final event.
    """
    name = await _primary(capability, ctx, key)
    provider = get_provider(capability, name)
    if not provider.capabilities.streaming:
        raise ProviderError("unsupported", f"{name} does not stream {capability.value}", provider=name)
    started = time.perf_counter()
    final: ASRPartial | None = None
    outcome: Literal["success", "error"] = "error"
    try:
        async for event in op(provider):
            if event.is_final:
                if event.meta is None:
                    event.meta = ProviderMeta(provider=name, model=None, is_mock=provider.is_mock)
                final = event
            yield event
        outcome = "success"
    except ProviderError as exc:
        log.warning(
            "ai_provider_error", capability=capability.value, provider=name, kind=exc.kind, streamed=True
        )
        raise
    finally:
        await record_usage(
            ctx,
            capability=capability,
            provider=name,
            model=final.meta.model if final and final.meta else None,
            usage=final.usage if final else None,
            latency_ms=int((time.perf_counter() - started) * 1000),
            is_mock=bool(getattr(provider, "is_mock", False)),
            outcome=outcome,
            fallback_from=None,
        )
