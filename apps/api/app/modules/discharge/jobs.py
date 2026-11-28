"""Registers discharge background jobs with the dispatcher."""

from app.modules.discharge import service  # noqa: F401  (the @job decorator registers discharge.generate)
