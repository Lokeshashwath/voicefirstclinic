"""Structured JSON logging with request context and PHI redaction.

Rule: log identifiers, never clinical or personal values. The redaction processor
is a safety net, not a licence to pass PHI to the logger.
"""

from __future__ import annotations

import logging
import sys
from collections.abc import MutableMapping
from typing import Any

import structlog

# Keys whose values are always redacted, wherever they appear in the event dict.
PHI_KEYS = frozenset(
    {
        "name",
        "full_name",
        "given_name",
        "family_name",
        "first_name",
        "last_name",
        "phone",
        "email",
        "address",
        "dob",
        "date_of_birth",
        "password",
        "new_password",
        "token",
        "refresh_token",
        "access_token",
        "text",
        "transcript",
        "content",
        "note",
        "notes",
        "emergency_contact",
        "medical_history_summary",
        "authorization",
        "cookie",
        "value",
        "substance_text",
        "display_text",
        "name_text",
    }
)
REDACTED = "[REDACTED]"


def _redact(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: (REDACTED if k.lower() in PHI_KEYS else _redact(v)) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_redact(v) for v in value]
    return value


def redact_phi(_: Any, __: str, event_dict: MutableMapping[str, Any]) -> MutableMapping[str, Any]:
    for key in list(event_dict.keys()):
        if key.lower() in PHI_KEYS:
            event_dict[key] = REDACTED
        elif key not in ("event", "timestamp", "level", "logger"):
            event_dict[key] = _redact(event_dict[key])
    return event_dict


def configure_logging(level: str = "INFO", json_output: bool = True) -> None:
    shared: list[Any] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        redact_phi,
    ]
    renderer: Any = structlog.processors.JSONRenderer() if json_output else structlog.dev.ConsoleRenderer()
    structlog.configure(
        processors=[*shared, structlog.processors.format_exc_info, renderer],
        wrapper_class=structlog.make_filtering_bound_logger(logging.getLevelName(level)),
        logger_factory=structlog.PrintLoggerFactory(sys.stdout),
        cache_logger_on_first_use=False,
    )
    logging.basicConfig(level=level, stream=sys.stdout, format="%(message)s")
    # uvicorn access logs include query strings; keep them but at warning level in prod.
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING if level != "DEBUG" else logging.INFO)


def get_logger(name: str | None = None) -> structlog.stdlib.BoundLogger:
    return structlog.get_logger(name)  # type: ignore[no-any-return]
