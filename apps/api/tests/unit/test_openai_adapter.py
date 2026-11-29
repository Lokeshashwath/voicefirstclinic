"""OpenAI adapter: request shape (Responses API, strict JSON schema, nothing stored), parsing, errors and cited
answers, against a local fake of the HTTP API. No network, no key."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

import httpx
import openai
import pytest

from app.ai.adapters import openai as adapter
from app.ai.interfaces import LLMInputs, ProviderError, SourceDocument
from app.modules.prescriptions.schemas import RxParse


def _response(text: str, *, status: str = "completed", content_type: str = "output_text") -> dict[str, Any]:
    part: dict[str, Any] = (
        {"type": "output_text", "text": text, "annotations": []}
        if content_type == "output_text"
        else {"type": "refusal", "refusal": text}
    )
    return {
        "id": "resp_test",
        "object": "response",
        "created_at": 1764400000,
        "model": "gpt-test",
        "status": status,
        "output": [
            {"type": "message", "id": "msg_1", "role": "assistant", "status": "completed", "content": [part]}
        ],
        "parallel_tool_calls": False,
        "tool_choice": "auto",
        "tools": [],
        "usage": {
            "input_tokens": 120,
            "output_tokens": 40,
            "total_tokens": 160,
            "input_tokens_details": {"cached_tokens": 0},
            "output_tokens_details": {"reasoning_tokens": 0},
        },
    }


@contextmanager
def fake_openai(reply: Callable[[dict[str, Any]], httpx.Response]) -> Iterator[list[dict[str, Any]]]:
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append({"path": request.url.path, "auth": request.headers.get("authorization"), "body": body})
        return reply(body)

    adapter.client_override = openai.AsyncOpenAI(
        api_key="test-key-not-real",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        max_retries=0,
    )
    try:
        yield seen
    finally:
        adapter.client_override = None


RX = {"items": [{"medicine_name_text": "Paracetamol", "source_quote": "Paracetamol 650 mg twice daily"}]}


async def test_structured_output_request_and_parse(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_MODEL", "gpt-5.6-sol")
    with fake_openai(
        lambda body: httpx.Response(200, json=_response(json.dumps(RxParse.model_validate(RX).model_dump())))
    ) as seen:
        result = await adapter.OpenAILLM().generate_structured(
            "rx_parse",
            RxParse,
            LLMInputs(
                instructions="Parse the dictation.",
                data={"dictation": "Paracetamol 650 mg"},
                max_output_tokens=900,
            ),
        )
    req = seen[0]
    assert req["path"].endswith("/responses") and req["auth"] == "Bearer test-key-not-real"
    body = req["body"]
    assert body["model"] == "gpt-5.6-sol" and body["instructions"] == "Parse the dictation."
    assert body["store"] is False  # clinical data is not kept on OpenAI's side
    assert body["max_output_tokens"] == 900 and body["reasoning"] == {"effort": "medium"}
    fmt = body["text"]["format"]
    assert fmt["type"] == "json_schema" and fmt["strict"] is True
    assert (
        "<consultation_data>" in body["input"][0]["content"]
    )  # untrusted data stays out of the instructions
    assert result.output.items[0].medicine_name_text == "Paracetamol"
    assert (
        result.meta.provider == "openai" and result.meta.is_mock is False and result.meta.model == "gpt-test"
    )
    assert (result.usage.input_units, result.usage.output_units) == (120, 40)


async def test_per_task_model_and_no_reasoning_for_non_reasoning_models(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENAI_MODEL", "gpt-5.6-sol")
    monkeypatch.setenv("OPENAI_MODEL__RX_PARSE", "gpt-4.1-mini")
    with fake_openai(lambda body: httpx.Response(200, json=_response(json.dumps({"items": []})))) as seen:
        await adapter.OpenAILLM().generate_structured("rx_parse", RxParse, LLMInputs(instructions="x"))
    assert seen[0]["body"]["model"] == "gpt-4.1-mini" and "reasoning" not in seen[0]["body"]


async def test_refusal_cut_off_and_rejected_key_are_errors_never_empty_results() -> None:
    llm = adapter.OpenAILLM()
    with (
        fake_openai(
            lambda body: httpx.Response(
                200, json=_response("I can't help with that.", content_type="refusal")
            )
        ),
        pytest.raises(ProviderError) as err,
    ):
        await llm.generate_structured("rx_parse", RxParse, LLMInputs(instructions="x"))
    assert err.value.kind == "refused"

    cut = _response('{"items": [')
    cut.update(status="incomplete", incomplete_details={"reason": "max_output_tokens"})
    with fake_openai(lambda body: httpx.Response(200, json=cut)), pytest.raises(ProviderError) as err:
        await llm.generate_structured("rx_parse", RxParse, LLMInputs(instructions="x"))
    assert err.value.kind == "invalid_input"

    with (
        fake_openai(
            lambda body: httpx.Response(
                401, json={"error": {"message": "bad key", "type": "invalid_request_error"}}
            )
        ),
        pytest.raises(ProviderError) as err,
    ):
        await llm.generate_structured("rx_parse", RxParse, LLMInputs(instructions="x"))
    assert err.value.kind == "auth"


async def test_cited_answer_keeps_only_known_documents() -> None:
    reply = {
        "not_found": False,
        "segments": [
            {
                "text": "Allergic to penicillin (rash).",
                "citations": [{"document_id": "allergy-1", "quote": "Penicillin: rash"}],
            },
            {"text": "Also sulfa.", "citations": [{"document_id": "invented-9", "quote": "Sulfa"}]},
        ],
    }
    docs = [SourceDocument(id="allergy-1", title="Allergy", text="Penicillin: rash (patient reported)")]
    with fake_openai(lambda body: httpx.Response(200, json=_response(json.dumps(reply)))) as seen:
        answer = await adapter.OpenAILLM().answer_with_citations("history_qa", "Any allergies?", docs)
    assert '<document id="allergy-1"' in seen[0]["body"]["input"][0]["content"]
    assert answer.not_found is False
    assert [(c.document_id, c.quote) for c in answer.citations] == [("allergy-1", "Penicillin: rash")]


async def test_not_found_and_no_documents() -> None:
    llm = adapter.OpenAILLM()
    with fake_openai(
        lambda body: httpx.Response(200, json=_response(json.dumps({"not_found": True, "segments": []})))
    ):
        answer = await llm.answer_with_citations(
            "history_qa", "Blood group?", [SourceDocument(id="a", title="t", text="x")]
        )
    assert answer.not_found and answer.answer == adapter.NOT_FOUND_TEXT
    assert (await llm.answer_with_citations("history_qa", "?", [])).not_found


def test_missing_key_is_a_config_problem(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr("app.ai.registry._env_snapshot", lambda: {})
    assert adapter.OpenAILLM.config_problems() == ["OPENAI_API_KEY is not set"]


def test_each_event_loop_gets_its_own_client(monkeypatch: pytest.MonkeyPatch) -> None:
    """A Celery worker runs every job in a new event loop; a client from an earlier loop must not be reused."""
    import asyncio

    monkeypatch.setenv("OPENAI_API_KEY", "test-key-not-real")

    async def current() -> openai.AsyncOpenAI:
        return adapter._client()

    first = asyncio.run(current())
    second = asyncio.run(current())
    assert first is not second

    async def twice() -> bool:
        return adapter._client() is adapter._client()

    assert asyncio.run(twice())  # within one loop the client (and its connection pool) is shared
