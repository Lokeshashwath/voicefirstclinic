"""Fake OpenAI Responses API (httpx MockTransport) returning documented-shape responses.

Lets the real adapter + official SDK run end to end (request building, strict JSON schema, parsing, refusal and
error handling) without network or credentials.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

import httpx
import openai

from app.ai.adapters import openai as adapter

_DOCUMENT = re.compile(r'<document id="([^"]+)"[^>]*>\n(.*?)\n</document>', re.DOTALL)


@dataclass
class FakeOpenAI:
    requests: list[dict[str, Any]] = field(default_factory=list)
    output: dict[str, Any] | None = None  # JSON the "model" returns
    status: int = 200

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.requests.append(body)
        if self.status != 200:
            return httpx.Response(self.status, json={"error": {"message": "x", "type": "api_error"}})
        content = body["input"][0]["content"]
        documents = _DOCUMENT.findall(content)
        if documents:  # cited answer: quote the first record verbatim
            doc_id, text = documents[0]
            reply: dict[str, Any] = {
                "not_found": False,
                "segments": [
                    {"text": "The record shows:", "citations": []},
                    {"text": text, "citations": [{"document_id": doc_id, "quote": text}]},
                ],
            }
        else:
            reply = (
                self.output
                if self.output is not None
                else {"chief_complaint": "Fever for 3 days", "status": "draft"}
            )
        return httpx.Response(
            200,
            json={
                "id": "resp_fake",
                "object": "response",
                "created_at": 1764400000,
                "model": body["model"],
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "id": "msg_fake",
                        "role": "assistant",
                        "status": "completed",
                        "content": [{"type": "output_text", "text": json.dumps(reply), "annotations": []}],
                    }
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
            },
        )


@contextmanager
def fake_openai(**kwargs: Any) -> Iterator[FakeOpenAI]:
    fake = FakeOpenAI(**kwargs)
    client = openai.AsyncOpenAI(
        api_key="test-key-not-real",
        max_retries=0,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(fake.handler)),
    )
    previous = adapter.client_override
    adapter.client_override = client
    try:
        yield fake
    finally:
        adapter.client_override = previous
