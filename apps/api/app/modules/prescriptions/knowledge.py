"""Drug-interaction knowledge: a licensed source only (CLINICAL_SAFETY.md).

The LLM never produces interaction claims. Without a configured licensed source the check reports itself
unavailable, and the UI must never turn that into "no interactions".
"""

from __future__ import annotations

from typing import Protocol

from app.core.config import get_settings
from app.core.db import utcnow
from app.modules.prescriptions.schemas import InteractionCheck

UNAVAILABLE_MESSAGE = (
    "No validated drug-interaction source is configured, so interactions were not checked. "
    "Check interactions yourself."
)


class DrugKnowledgeProvider(Protocol):
    name: str

    async def check_interactions(self, generic_names: list[str]) -> InteractionCheck: ...


class NoInteractionSource:
    name = "none"

    async def check_interactions(self, generic_names: list[str]) -> InteractionCheck:
        return InteractionCheck(status="unavailable", message=UNAVAILABLE_MESSAGE, checked_at=utcnow())


def get_knowledge_provider() -> DrugKnowledgeProvider:
    configured = get_settings().drug_knowledge_provider
    if configured == "none":
        return NoInteractionSource()
    raise RuntimeError(f"Unknown DRUG_KNOWLEDGE_PROVIDER: {configured}")  # a licensed adapter goes here
