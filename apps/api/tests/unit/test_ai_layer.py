"""AI provider layer: routing per capability/language, fallback rules, production guard."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from app.ai import registry
from app.ai.interfaces import Capability, ProviderError, ProviderMeta, TranslationResult
from app.ai.interfaces.common import AIProvider
from app.ai.registry import AIConfigError, RoutingConfig, register_adapter
from app.ai.service import AICallContext, call


class _Failing(AIProvider):
    name = "failing"
    kind = "transient"

    async def translate(self, text: str, source: str, target: str, glossary: object) -> TranslationResult:
        raise ProviderError(self.kind, "vendor down", provider=self.name)  # type: ignore[arg-type]


@register_adapter(Capability.MT, "test_transient")
class _Transient(_Failing):
    name = "test_transient"


@register_adapter(Capability.MT, "test_refused")
class _Refused(_Failing):
    name = "test_refused"
    kind = "refused"


@register_adapter(Capability.MT, "test_ok")
class _Ok(AIProvider):
    name = "test_ok"

    async def translate(self, text: str, source: str, target: str, glossary: object) -> TranslationResult:
        return TranslationResult(
            meta=ProviderMeta(provider="test_ok"), text=text.upper(), source=source, target=target
        )


@pytest.fixture
def routing(monkeypatch: pytest.MonkeyPatch) -> Any:
    def _set(env: dict[str, str]) -> None:
        config = RoutingConfig.from_env(env)
        monkeypatch.setattr(registry, "get_routing", lambda: config)
        import app.ai.service as service

        monkeypatch.setattr(service, "get_routing", lambda: config)

    return _set  # type: ignore[return-value]


def test_each_capability_is_configured_independently() -> None:
    cfg = RoutingConfig.from_env(
        {
            "AI_ASR_PROVIDER": "google",
            "AI_ASR_PROVIDER__kn": "sarvam",
            "AI_ASR_FALLBACK": "azure, google",
            "AI_MT_PROVIDER": "google",
            "AI_MT_PROVIDER__kn-en": "ai4bharat",
            "AI_TTS_PROVIDER": "azure",
            "AI_LLM_PROVIDER": "anthropic",
            "AI_LLM_MODEL__history_qa": "claude-sonnet-5-5",
        }
    )
    assert cfg.routes[Capability.ASR].chain("kn") == ["sarvam", "azure", "google"]
    assert cfg.routes[Capability.ASR].chain("hi") == ["google", "azure"]
    assert cfg.routes[Capability.MT].chain("kn-en") == ["ai4bharat"]
    assert cfg.routes[Capability.MT].chain("en-kn") == ["google"]
    assert cfg.routes[Capability.TTS].chain() == ["azure"]
    assert cfg.routes[Capability.LANGID].default == "mock"  # unset capability defaults to mock (dev)
    assert cfg.model_for_task("history_qa") == "claude-sonnet-5-5"
    assert cfg.model_for_task("scribe_extract") == "claude-opus-5-5"


def test_production_guard_rejects_mocks_and_unknown_providers() -> None:
    mock_cfg = RoutingConfig.from_env({"AI_ALLOW_MOCK": "false"})
    with pytest.raises(AIConfigError, match="mock"):
        mock_cfg.validate(production=True)
    with pytest.raises(AIConfigError, match="not available"):
        RoutingConfig.from_env({"AI_ASR_PROVIDER": "nonexistent"}).validate(production=False)
    RoutingConfig.from_env({"AI_ALLOW_MOCK": "true"}).validate(production=False)


def _ctx() -> AICallContext:
    return AICallContext(organization_id=uuid.uuid4())


async def test_fallback_on_transient_error(routing) -> None:  # type: ignore[no-untyped-def]
    routing({"AI_MT_PROVIDER": "test_transient", "AI_MT_FALLBACK": "test_ok"})
    result = await call(
        Capability.MT, lambda p: p.translate("hello", "en", "kn", None), ctx=_ctx(), key="en-kn"
    )
    assert result.text == "HELLO"
    assert result.meta.provider == "test_ok"
    assert result.meta.fallback_from == "test_transient"


async def test_no_silent_fallback_on_refusal(routing) -> None:  # type: ignore[no-untyped-def]
    routing({"AI_MT_PROVIDER": "test_refused", "AI_MT_FALLBACK": "test_ok"})
    with pytest.raises(ProviderError) as exc:
        await call(Capability.MT, lambda p: p.translate("hello", "en", "kn", None), ctx=_ctx())
    assert exc.value.kind == "refused"


async def test_last_provider_error_is_raised(routing) -> None:  # type: ignore[no-untyped-def]
    routing({"AI_MT_PROVIDER": "test_transient"})
    with pytest.raises(ProviderError):
        await call(Capability.MT, lambda p: p.translate("x", "en", "hi", None), ctx=_ctx())


async def test_language_override_routes_to_specific_provider(routing) -> None:  # type: ignore[no-untyped-def]
    routing({"AI_MT_PROVIDER": "mock", "AI_MT_PROVIDER__kn-en": "test_ok"})
    kn = await call(
        Capability.MT, lambda p: p.translate("namaskara", "kn", "en", None), ctx=_ctx(), key="kn-en"
    )
    hi = await call(
        Capability.MT, lambda p: p.translate("namaste", "hi", "en", None), ctx=_ctx(), key="hi-en"
    )
    assert kn.meta.provider == "test_ok" and kn.meta.is_mock is False
    assert hi.meta.provider == "mock" and hi.meta.is_mock is True
