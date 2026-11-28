from __future__ import annotations

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from app.core.deps import CurrentUser, CurrentUserDep, DbSession, require
from app.core.errors import NotFound
from app.core.languages import Language
from app.modules.audit.service import audit
from app.modules.organizations.models import Organization

router = APIRouter(prefix="/organizations", tags=["organizations"])


class OrganizationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    slug: str
    org_type: str
    operating_mode: str
    country_code: str
    timezone: str
    default_language: str
    audio_retention_days: int
    status: str


class OrganizationUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str | None = Field(default=None, min_length=2, max_length=200)
    operating_mode: Literal["standalone", "integrated", "hybrid"] | None = None
    default_language: Language | None = None
    timezone: str | None = Field(default=None, max_length=64)
    audio_retention_days: int | None = Field(default=None, ge=0, le=3650)


async def _current_org(session: DbSession, user: CurrentUser) -> Organization:
    org = await session.get(Organization, user.org_id)
    if org is None or org.deleted_at is not None:
        raise NotFound()
    return org


@router.get("/current", response_model=OrganizationOut)
async def get_current(user: CurrentUserDep, session: DbSession) -> Organization:
    return await _current_org(session, user)


@router.put("/current", response_model=OrganizationOut)
async def update_current(
    data: OrganizationUpdate,
    request: Request,
    session: DbSession,
    user: Annotated[CurrentUser, Depends(require("org:manage"))],
) -> Organization:
    org = await _current_org(session, user)
    changes = data.model_dump(exclude_unset=True, exclude_none=True)
    for field, value in changes.items():
        setattr(org, field, value)
    await audit(
        session,
        request=request,
        action="organization.update",
        organization_id=org.id,
        actor_user_id=user.id,
        resource_type="organization",
        resource_id=org.id,
        metadata={"fields": sorted(changes)},
    )
    await session.flush()
    await session.refresh(org)
    return org
