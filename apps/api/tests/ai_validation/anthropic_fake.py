"""Fake Anthropic Messages API (httpx2.MockTransport) returning documented-shape responses.

Lets the real adapter + official SDK run end to end (request building, structured-output parsing,
refusal and error handling) without network or credentials.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

import anthropic
import httpx2

from app.ai.adapters import anthropic as adapter


@dataclass
class FakeAnthropic:
    requests: list[dict[str, Any]] = field(default_factory=list)
    output: dict[str, Any] | None = None  # JSON the "model" returns; defaults to echoing a mock_output
    stop_reason: str = "end_turn"
    status: int = 200

    def handler(self, request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content)
        self.requests.append(body)
        if self.status != 200:
            return httpx2.Response(
                self.status, json={"type": "error", "error": {"type": "api_error", "message": "x"}}
            )
        documents = [
            block
            for message in body.get("messages", [])
            if isinstance(message.get("content"), list)
            for block in message["content"]
            if block.get("type") == "document"
        ]
        if documents and self.stop_reason != "refusal":
            # Cited answer, in the documented shape: text blocks with char_location citations.
            data = documents[0]["source"]["data"]
            content: list[dict[str, Any]] = [
                {"type": "text", "text": "The record shows: "},
                {
                    "type": "text",
                    "text": data,
                    "citations": [
                        {
                            "type": "char_location",
                            "cited_text": data,
                            "document_index": 0,
                            "document_title": documents[0].get("title"),
                            "start_char_index": 0,
                            "end_char_index": len(data),
                        }
                    ],
                },
            ]
        else:
            text = json.dumps(
                self.output if self.output is not None else {"chief_complaint": "Fever for 3 days"}
            )
            content = [] if self.stop_reason == "refusal" else [{"type": "text", "text": text}]
        return httpx2.Response(
            200,
            json={
                "id": "msg_fake",
                "type": "message",
                "role": "assistant",
                "model": body["model"],
                "content": content,
                "stop_reason": self.stop_reason,
                "stop_sequence": None,
                "usage": {"input_tokens": 120, "output_tokens": 40},
            },
        )


@contextmanager
def fake_anthropic(**kwargs: Any) -> Iterator[FakeAnthropic]:
    fake = FakeAnthropic(**kwargs)
    client = anthropic.AsyncAnthropic(
        api_key="test-key-not-real",
        max_retries=0,
        http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(fake.handler)),
    )
    previous = adapter.client_override
    adapter.client_override = client
    try:
        yield fake
    finally:
        adapter.client_override = previous
