"""Registers scribe background jobs with the dispatcher."""

from app.modules.scribe import service  # noqa: F401  (the @job decorator registers scribe.generate)
