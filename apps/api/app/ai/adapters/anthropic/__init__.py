"""Anthropic Claude adapter for the LLM capability (AI_PROVIDERS.md § 7.1).

Official `anthropic` SDK (1.x). Structured output via `messages.parse(output_format=...)`, which
validates the response against the Pydantic schema. Current models think adaptively by default and
reject `temperature` and forced tool choice, so neither is sent; depth is set with `effort`.
A `refusal` stop reason is surfaced as a non-retryable ProviderError, never an empty result.
"""

from __future__ import annotations

import json
import os
import time
from functools import lru_cache
from typing import Any, TypeVar

import anthropic
from pydantic import BaseModel

from app.ai.interfaces import (
    AIProvider,
    CitedAnswer,
    LLMInputs,
    ProviderCapabilities,
    ProviderError,
    ProviderMeta,
    SourceDocument,
    StructuredResult,
    Usage,
)
from app.ai.interfaces.common import Capability
from app.ai.registry import get_routing, register_adapter

PROVIDER = "anthropic"
T = TypeVar("T", bound=BaseModel)

# Effort per task (Claude Opus 5.5 defaults to "medium"; clinical extraction warrants "high").
TASK_EFFORT = {"scribe_extract": "high", "scribe_section": "high"}
TIMEOUT_SECONDS = 180.0


# Tests replace this to inject an httpx2.MockTransport (the SDK uses httpx2, not httpx).
client_override: anthropic.AsyncAnthropic | None = None


@lru_cache
def _default_client() -> anthropic.AsyncAnthropic:
    return anthropic.AsyncAnthropic(timeout=TIMEOUT_SECONDS, max_retries=2)


def _client() -> anthropic.AsyncAnthropic:
    return client_override or _default_client()


def _error(exc: Exception) -> ProviderError:
    if isinstance(exc, anthropic.APITimeoutError | anthropic.APIConnectionError):
        return ProviderError("transient", "Anthropic API unreachable or timed out", provider=PROVIDER)
    if isinstance(exc, anthropic.RateLimitError):
        return ProviderError("rate_limited", "Anthropic API rate limit", provider=PROVIDER)
    if isinstance(exc, anthropic.AuthenticationError | anthropic.PermissionDeniedError):
        return ProviderError("auth", "Anthropic API credentials rejected", provider=PROVIDER)
    if isinstance(
        exc, anthropic.BadRequestError | anthropic.NotFoundError | anthropic.UnprocessableEntityError
    ):
        return ProviderError("invalid_input", "Anthropic API rejected the request", provider=PROVIDER)
    if isinstance(exc, anthropic.APIStatusError):
        return ProviderError("transient", f"Anthropic API error {exc.status_code}", provider=PROVIDER)
    return ProviderError("transient", "Anthropic API call failed", provider=PROVIDER)


@register_adapter(Capability.LLM, PROVIDER)
class AnthropicLLM(AIProvider):
    name = PROVIDER
    is_mock = False
    # citations: enabled in Phase 4 (patient history Q&A)
    capabilities = ProviderCapabilities(languages=[], extras={"structured_output": True, "citations": False})

    @classmethod
    def config_problems(cls) -> list[str]:
        if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
            return []
        from app.ai.registry import _env_snapshot

        env = _env_snapshot()
        return (
            []
            if env.get("ANTHROPIC_API_KEY") or env.get("ANTHROPIC_AUTH_TOKEN")
            else ["ANTHROPIC_API_KEY is not set"]
        )

    async def generate_structured(self, task: str, schema: type[T], inputs: LLMInputs) -> StructuredResult[T]:
        model = get_routing().model_for_task(task)
        # Untrusted clinical data is delimited and kept out of the instructions (prompt-injection hygiene).
        user_content = (
            "<consultation_data>\n" + json.dumps(inputs.data, ensure_ascii=False) + "\n</consultation_data>"
        )
        output_config: Any = {"effort": inputs.effort or TASK_EFFORT.get(task, "medium")}
        started = time.perf_counter()
        try:
            response = await _client().messages.parse(
                model=model,
                max_tokens=inputs.max_output_tokens,
                system=inputs.instructions,
                messages=[{"role": "user", "content": user_content}],
                output_format=schema,
                output_config=output_config,
            )
        except anthropic.APIError as exc:
            raise _error(exc) from exc
        if response.stop_reason == "refusal":
            raise ProviderError("refused", "The model declined this request", provider=PROVIDER)
        if response.stop_reason == "max_tokens":
            raise ProviderError(
                "invalid_input", "The output was cut off (max_tokens); input too long", provider=PROVIDER
            )
        parsed: Any = response.parsed_output
        if parsed is None:
            raise ProviderError("transient", "The model returned no structured output", provider=PROVIDER)
        meta = ProviderMeta(
            provider=PROVIDER,
            model=response.model,
            is_mock=False,
            latency_ms=int((time.perf_counter() - started) * 1000),
            request_id=getattr(response, "_request_id", None),
        )
        usage = Usage(
            input_units=response.usage.input_tokens,
            output_units=response.usage.output_tokens,
            unit_type="tokens",
        )
        result_type: Any = StructuredResult[schema]  # type: ignore[valid-type]
        return result_type(meta=meta, output=parsed, usage=usage)  # type: ignore[no-any-return]

    async def answer_with_citations(
        self, task: str, question: str, documents: list[SourceDocument]
    ) -> CitedAnswer:
        # Implemented in Phase 4 (patient history Q&A with document citations).
        raise ProviderError("unsupported", "Cited answers arrive in Phase 4", provider=PROVIDER)
