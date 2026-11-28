"""Patient history: cited summary and cited Q&A. Read-only; every use is audited (questions not logged)."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Request

from app.core.deps import CurrentUser, TenantSession, require
from app.modules.audit.service import audit
from app.modules.billing.service import require_feature, require_quota
from app.modules.history import service
from app.modules.history.schemas import AskIn, AskOut, HistorySummaryOut

router = APIRouter(prefix="/patients/{patient_id}/history", tags=["history"])
Reader = Annotated[CurrentUser, Depends(require("patient:read"))]


@router.post(
    "/summary",
    response_model=HistorySummaryOut,
    dependencies=[Depends(require_feature("patient_history")), Depends(require_quota("ai_llm_tokens"))],
)
async def summary(
    patient_id: uuid.UUID, request: Request, user: Reader, session: TenantSession
) -> HistorySummaryOut:
    out = await service.summary(session, user.org_id, user.id, patient_id)
    await audit(
        session,
        request=request,
        action="patient.history_summary",
        organization_id=user.org_id,
        actor_user_id=user.id,
        resource_type="patient",
        resource_id=patient_id,
        patient_id=patient_id,
        metadata={"records": out.records},
    )
    return out


@router.post(
    "/ask",
    response_model=AskOut,
    dependencies=[Depends(require_feature("patient_history")), Depends(require_quota("ai_llm_tokens"))],
)
async def ask(
    patient_id: uuid.UUID, data: AskIn, request: Request, user: Reader, session: TenantSession
) -> AskOut:
    out = await service.ask(session, user.org_id, user.id, patient_id, data.question)
    await audit(
        session,
        request=request,
        action="patient.history_ask",
        organization_id=user.org_id,
        actor_user_id=user.id,
        resource_type="patient",
        resource_id=patient_id,
        patient_id=patient_id,
        metadata={
            "records_considered": out.records_considered,
            "not_found": out.not_found,
            "statements": len(out.statements),
            "dropped_unverified": out.dropped_unverified,
        },
    )
    return out
