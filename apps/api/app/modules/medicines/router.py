from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, status

from app.core.deps import CurrentUser, TenantSession, require
from app.modules.audit.service import audit
from app.modules.medicines import service
from app.modules.medicines.schemas import MedicineCreate, MedicineHit, MedicineOut

router = APIRouter(prefix="/medicines", tags=["medicines"])
Prescriber = Annotated[CurrentUser, Depends(require("rx:draft"))]
OrgAdmin = Annotated[CurrentUser, Depends(require("org:manage"))]


@router.get("", response_model=list[MedicineHit])
async def search(
    user: Prescriber,
    session: TenantSession,
    q: Annotated[str, Query(min_length=2, max_length=100)],
    limit: Annotated[int, Query(ge=1, le=25)] = 10,
) -> list[MedicineHit]:
    """Search generic names, brands and synonyms (trigram). Global catalogue + this organization's entries."""
    return await service.search(session, user.org_id, q, limit)


@router.get("/{medicine_id}", response_model=MedicineOut)
async def get(medicine_id: uuid.UUID, user: Prescriber, session: TenantSession) -> MedicineOut:
    return service.to_out(await service.get(session, user.org_id, medicine_id))


@router.post("", response_model=MedicineOut, status_code=status.HTTP_201_CREATED)
async def create_local(
    data: MedicineCreate, request: Request, user: OrgAdmin, session: TenantSession
) -> MedicineOut:
    """Add an organization-local entry (e.g. a formulary item missing from the global catalogue)."""
    row = await service.create_local(session, user.org_id, data)
    await audit(
        session,
        request=request,
        action="medicine.create_local",
        organization_id=user.org_id,
        actor_user_id=user.id,
        resource_type="medicine",
        resource_id=row.id,
    )
    return service.to_out(row)
