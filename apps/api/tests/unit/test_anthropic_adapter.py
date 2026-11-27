"""Claude adapter through the official SDK against a documented-shape fake API."""

from __future__ import annotations

import pytest
from pydantic import BaseModel

from app.ai.adapters.anthropic import AnthropicLLM
from app.ai.interfaces import LLMInputs, ProviderError
from tests.ai_validation.anthropic_fake import fake_anthropic


class Out(BaseModel):
    chief_complaint: str


async def test_request_shape_and_parsing() -> None:
    with fake_anthropic() as fake:
        result = await AnthropicLLM().generate_structured(
            "scribe_extract",
            Out,
            LLMInputs(
                instructions="SYSTEM RULES", data={"transcript_segments": [{"id": "s1", "text": "fever"}]}
            ),
        )
    assert result.output.chief_complaint == "Fever for 3 days"
    assert result.meta.provider == "anthropic" and result.meta.model == "claude-opus-5-5"
    assert result.usage.input_units == 120 and result.usage.unit_type == "tokens"
    req = fake.requests[0]
    assert req["model"] == "claude-opus-5-5"
    assert req["system"] == "SYSTEM RULES"
    assert req["output_config"]["effort"] == "high"  # set explicitly for clinical extraction
    assert req["output_config"]["format"]["type"] == "json_schema"
    assert "temperature" not in req and "tool_choice" not in req  # rejected by current models
    user = req["messages"][0]["content"]
    assert user.startswith("<consultation_data>") and '"fever"' in user  # data delimited, not instructions


async def test_refusal_is_an_error_not_an_empty_note() -> None:
    with fake_anthropic(stop_reason="refusal"), pytest.raises(ProviderError) as exc:
        await AnthropicLLM().generate_structured("scribe_extract", Out, LLMInputs(instructions="x"))
    assert exc.value.kind == "refused" and not exc.value.retryable


@pytest.mark.parametrize(
    ("status", "kind"), [(401, "auth"), (429, "rate_limited"), (400, "invalid_input"), (529, "transient")]
)
async def test_error_mapping(status: int, kind: str) -> None:
    with fake_anthropic(status=status), pytest.raises(ProviderError) as exc:
        await AnthropicLLM().generate_structured("scribe_extract", Out, LLMInputs(instructions="x"))
    assert exc.value.kind == kind


def test_missing_key_is_reported_at_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    monkeypatch.setattr("app.ai.registry._env_snapshot", lambda: {})
    assert AnthropicLLM.config_problems() == ["ANTHROPIC_API_KEY is not set"]
