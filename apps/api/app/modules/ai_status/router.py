"""GET /ai/capabilities — which provider serves each capability (and whether it is a mock)."""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from app.ai.interfaces.common import Capability
from app.ai.registry import available_adapters, get_provider, get_routing
from app.core.config import get_settings
from app.core.deps import CurrentUserDep

router = APIRouter(prefix="/ai", tags=["ai"])


class ProviderInfo(BaseModel):
    provider: str
    is_mock: bool
    languages: list[str]


class CapabilityInfo(BaseModel):
    capability: str
    default: ProviderInfo
    overrides: dict[str, ProviderInfo]
    fallbacks: list[ProviderInfo]
    available_adapters: list[str]
    model: str | None = None


class CapabilitiesResponse(BaseModel):
    supported_languages: list[str]
    any_mock: bool
    mock_notice: str | None
    demo_notice: str | None = None  # DEMO_SKIP_CONSENT: patient consent is not asked
    capabilities: list[CapabilityInfo]


def _info(capability: Capability, name: str) -> ProviderInfo:
    provider = get_provider(capability, name)
    return ProviderInfo(
        provider=name, is_mock=bool(provider.is_mock), languages=list(provider.capabilities.languages)
    )


@router.get("/capabilities", response_model=CapabilitiesResponse)
async def capabilities(_: CurrentUserDep) -> CapabilitiesResponse:
    routing = get_routing()
    items: list[CapabilityInfo] = []
    for cap in Capability:
        route = routing.routes[cap]
        items.append(
            CapabilityInfo(
                capability=cap.value,
                default=_info(cap, route.default),
                overrides={k: _info(cap, v) for k, v in sorted(route.overrides.items())},
                fallbacks=[_info(cap, f) for f in route.fallbacks],
                available_adapters=available_adapters(cap),
                model=routing.llm_model if cap is Capability.LLM else None,
            )
        )
    any_mock = any(i.default.is_mock or any(o.is_mock for o in i.overrides.values()) for i in items)
    return CapabilitiesResponse(
        supported_languages=get_settings().languages,
        any_mock=any_mock,
        mock_notice="DEVELOPMENT ONLY — NOT REAL AI. One or more AI capabilities use mock providers."
        if any_mock
        else None,
        demo_notice="DEMO MODE — patient consent is not asked. Synthetic patients only."
        if get_settings().demo_skip_consent
        else None,
        capabilities=items,
    )
