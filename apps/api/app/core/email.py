"""Outbound email through a pluggable backend (SMTP, in-memory for tests, console)."""

from __future__ import annotations

import smtplib
from dataclasses import dataclass, field
from email.message import EmailMessage

import structlog
from starlette.concurrency import run_in_threadpool

from app.core.config import get_settings

log = structlog.get_logger(__name__)


@dataclass
class SentEmail:
    to: str
    subject: str
    body: str


@dataclass
class MemoryOutbox:
    messages: list[SentEmail] = field(default_factory=list)

    def clear(self) -> None:
        self.messages.clear()

    def last_to(self, to: str) -> SentEmail | None:
        for msg in reversed(self.messages):
            if msg.to == to:
                return msg
        return None


memory_outbox = MemoryOutbox()


def _send_smtp(msg: EmailMessage) -> None:
    s = get_settings()
    with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=10) as smtp:
        if s.smtp_use_tls:
            smtp.starttls()
        if s.smtp_username:
            smtp.login(s.smtp_username, s.smtp_password)
        smtp.send_message(msg)


async def send_email(to: str, subject: str, body: str) -> None:
    settings = get_settings()
    if settings.email_backend == "memory":
        memory_outbox.messages.append(SentEmail(to=to, subject=subject, body=body))
        return
    if settings.email_backend == "console":
        log.info("email_console_backend", subject=subject)  # body may contain tokens: never logged
        return
    msg = EmailMessage()
    msg["From"] = settings.smtp_from
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    try:
        await run_in_threadpool(_send_smtp, msg)
    except (OSError, smtplib.SMTPException) as exc:
        # Do not fail the user's request (e.g. registration) because mail is down; surface in logs.
        log.error("email_send_failed", subject=subject, error_type=type(exc).__name__)
