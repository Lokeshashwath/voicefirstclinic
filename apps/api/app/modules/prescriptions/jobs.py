"""Background job: a prescription draft from a finished consultation's conversation."""

from __future__ import annotations

import uuid
from typing import Any

import structlog

from app.ai.interfaces import ProviderError
from app.core.db import get_sessionmaker, set_tenant
from app.core.errors import AppError
from app.jobs.dispatch import job
from app.modules.audit.service import audit
from app.modules.consultations.models import Consultation
from app.modules.prescriptions import service

log = structlog.get_logger(__name__)


@job("prescription.from_consultation")
async def from_consultation_job(payload: dict[str, Any]) -> None:
    org_id, consultation_id, user_id = (
        uuid.UUID(payload[k]) for k in ("org_id", "consultation_id", "user_id")
    )
    async with get_sessionmaker()() as session:
        await set_tenant(session, org_id)
        c = await session.get(Consultation, consultation_id)
        if c is None or c.organization_id != org_id:
            return
        try:
            rx = await service.draft_from_consultation(session, c, user_id)
        except (ProviderError, AppError) as exc:
            await session.rollback()
            log.warning("rx_from_consultation_failed", error_type=type(exc).__name__)
            return
        if rx is None:
            await session.rollback()  # nothing to prescribe: leave no empty draft behind
            log.info("rx_from_consultation_empty", consultation_id=str(consultation_id))
            return
        await audit(
            session,
            action="prescription.draft_from_consultation",
            organization_id=org_id,
            actor_user_id=user_id,
            actor_type="ai_job",
            resource_type="prescription",
            resource_id=rx.id,
            patient_id=c.patient_id,
            metadata={"consultation_id": str(c.id), "items": len(service.content_of(rx).items)},
        )
        await session.commit()
