"""Adapter registry and per-capability routing (ADR-0003).

Configuration (environment or .env), one independent block per capability:

    AI_<CAP>_PROVIDER=<name>              default provider for the capability
    AI_<CAP>_PROVIDER__<key>=<name>       override for a language ("kn"), pair ("kn-en") or task
    AI_<CAP>_FALLBACK=<a>,<b>             tried in order on transient/rate-limit errors only
    AI_LLM_MODEL / AI_LLM_MODEL__<task>   model per task for the LLM capability

<CAP> is one of ASR, LANGID, MT, TTS, LLM, EXTRACTION.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, TypeVar

from dotenv import dotenv_values

from app.ai.interfaces.common import AIProvider, Capability

P = TypeVar("P", bound=type[AIProvider])

_ADAPTERS: dict[tuple[Capability, str], type[AIProvider]] = {}
_INSTANCES: dict[tuple[Capability, str], AIProvider] = {}


def register_adapter(capability: Capability, name: str) -> Callable[[P], P]:
    def _decorator(cls: P) -> P:
        _ADAPTERS[(capability, name)] = cls
        return cls

    return _decorator


def available_adapters(capability: Capability) -> list[str]:
    _load_builtin_adapters()
    return sorted(name for cap, name in _ADAPTERS if cap == capability)


def _load_builtin_adapters() -> None:
    # Importing registers them. Real vendor adapters are added here as they are implemented.
    import app.ai.adapters.anthropic
    import app.ai.adapters.mock
    import app.ai.adapters.openai
    import app.ai.adapters.sarvam  # noqa: F401


class AIConfigError(RuntimeError):
    pass


@dataclass(frozen=True)
class CapabilityRoute:
    default: str
    overrides: dict[str, str] = field(default_factory=dict)
    fallbacks: tuple[str, ...] = ()

    def chain(self, key: str | None = None) -> list[str]:
        primary = self.overrides.get(key, self.default) if key else self.default
        ordered = [primary, *self.fallbacks]
        return list(dict.fromkeys(p for p in ordered if p))

    def all_providers(self) -> set[str]:
        return {self.default, *self.overrides.values(), *self.fallbacks} - {""}


@dataclass(frozen=True)
class RoutingConfig:
    routes: dict[Capability, CapabilityRoute]
    llm_model: str
    llm_task_models: dict[str, str]
    allow_mock: bool

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> RoutingConfig:
        upper = {k.upper(): v.strip() for k, v in env.items() if v is not None}
        routes: dict[Capability, CapabilityRoute] = {}
        for cap in Capability:
            prefix = f"AI_{cap.value.upper()}_PROVIDER"
            overrides = {
                k[len(prefix) + 2 :].lower(): v for k, v in upper.items() if k.startswith(prefix + "__") and v
            }
            fallbacks = tuple(
                f.strip() for f in upper.get(f"AI_{cap.value.upper()}_FALLBACK", "").split(",") if f.strip()
            )
            routes[cap] = CapabilityRoute(
                default=upper.get(prefix, "mock") or "mock", overrides=overrides, fallbacks=fallbacks
            )
        task_models = {
            k[len("AI_LLM_MODEL__") :].lower(): v
            for k, v in upper.items()
            if k.startswith("AI_LLM_MODEL__") and v
        }
        allow_mock = upper.get("AI_ALLOW_MOCK", "true").lower() in ("1", "true", "yes")
        return cls(
            routes=routes,
            llm_model=upper.get("AI_LLM_MODEL", "claude-opus-5-5") or "claude-opus-5-5",
            llm_task_models=task_models,
            allow_mock=allow_mock,
        )

    def model_for_task(self, task: str | None) -> str:
        return self.llm_task_models.get((task or "").lower(), self.llm_model)

    def uses_mock(self) -> bool:
        return any(
            _ADAPTERS.get((cap, name), AIProvider).is_mock or name == "mock"
            for cap, route in self.routes.items()
            for name in route.all_providers()
        )

    def validate(self, *, production: bool) -> None:
        _load_builtin_adapters()
        problems: list[str] = []
        for cap, route in self.routes.items():
            for name in sorted(route.all_providers()):
                cls = _ADAPTERS.get((cap, name))
                if cls is None:
                    problems.append(
                        f"{cap.value}: provider '{name}' is not available "
                        f"(available: {', '.join(available_adapters(cap)) or 'none'})"
                    )
                elif cls.is_mock and (production or not self.allow_mock):
                    problems.append(f"{cap.value}: mock provider configured but mocks are not allowed")
                else:
                    problems.extend(f"{cap.value}/{name}: {p}" for p in cls.config_problems())
        if production and self.allow_mock:
            problems.append("AI_ALLOW_MOCK must be false in production")
        if problems:
            raise AIConfigError("AI provider configuration invalid: " + "; ".join(problems))


def _env_snapshot() -> dict[str, str]:
    merged: dict[str, str] = {}
    for candidate in (Path("../../.env"), Path(".env")):
        if candidate.exists():
            merged.update({k: v for k, v in dotenv_values(candidate).items() if v is not None})
    merged.update(os.environ)
    return merged


@lru_cache
def get_routing() -> RoutingConfig:
    _load_builtin_adapters()
    return RoutingConfig.from_env(_env_snapshot())


def get_provider(capability: Capability, name: str) -> Any:
    _load_builtin_adapters()
    key = (capability, name)
    if key not in _INSTANCES:
        cls = _ADAPTERS.get(key)
        if cls is None:
            raise AIConfigError(f"{capability.value}: provider '{name}' is not registered")
        _INSTANCES[key] = cls()
    return _INSTANCES[key]


def reset_registry_cache() -> None:
    """Tests only: re-read configuration."""
    get_routing.cache_clear()
    _INSTANCES.clear()
