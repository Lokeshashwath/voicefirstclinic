"""Audit logging. Metadata must contain identifiers and field NAMES only, never values."""

from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.rate_limit import client_ip_address
from app.modules.audit.models import AuditLog


async def audit(
    session: AsyncSession,
    *,
    action: str,
    request: Request | None = None,
    organization_id: uuid.UUID | None = None,
    actor_user_id: uuid.UUID | None = None,
    actor_type: Literal["user", "system", "integration", "ai_job"] = "user",
    resource_type: str | None = None,
    resource_id: uuid.UUID | None = None,
    patient_id: uuid.UUID | None = None,
    outcome: Literal["success", "denied", "error"] = "success",
    metadata: dict[str, Any] | None = None,
) -> None:
    session.add(
        AuditLog(
            organization_id=organization_id,
            actor_user_id=actor_user_id,
            actor_type=actor_type,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            patient_id=patient_id,
            outcome=outcome,
            ip=client_ip_address(request) if request else None,
            user_agent=(request.headers.get("user-agent", "")[:400] or None) if request else None,
            request_id=getattr(request.state, "request_id", None) if request else None,
            metadata_=metadata or {},
        )
    )
    await session.flush()
