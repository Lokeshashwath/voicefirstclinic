"""Organization translation glossary: staff propose terms, an administrator approves them (Phase 2 follow-up).

Only approved entries are applied, and only in their language direction: the term is masked before machine
translation and replaced by the approved translation after it (app.ai.safety.protect). Medicine names keep
their original spelling regardless. Entries are tenant data (RLS); every change is audited by the router.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import CurrentUser, TenantSession, require
from app.core.errors import AppError, Conflict, Forbidden, NotFound
from app.core.languages import Language
from app.modules.audit.service import audit
from app.modules.translation.models import GLOSSARY_CATEGORIES, TranslationGlossary

router = APIRouter(prefix="/translation/glossary", tags=["translation"])
Translator = Annotated[CurrentUser, Depends(require("translation:use"))]
Approver = Annotated[CurrentUser, Depends(require("translation:use", "org:manage"))]
Category = Literal["drug", "unit", "anatomy", "procedure", "phrase", "other"]
assert set(GLOSSARY_CATEGORIES) == set(Category.__args__)  # type: ignore[attr-defined]


class GlossaryIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    term: str = Field(min_length=2, max_length=200)
    source_language: Language
    target_language: Language
    preferred_translation: str = Field(min_length=1, max_length=300)
    category: Category = "other"

    @model_validator(mode="after")
    def _different_languages(self) -> GlossaryIn:
        if self.source_language == self.target_language:
            raise ValueError("Source and target language must differ")
        if any(ch in self.term + self.preferred_translation for ch in "[]"):
            raise ValueError("Square brackets are reserved")  # they delimit translation placeholders
        return self


class GlossaryOut(BaseModel):
    id: uuid.UUID
    term: str
    source_language: str
    target_language: str
    preferred_translation: str
    category: str
    status: str
    proposed_by: uuid.UUID | None
    approved_by: uuid.UUID | None


def _out(g: TranslationGlossary) -> GlossaryOut:
    return GlossaryOut(
        id=g.id,
        term=g.term,
        source_language=g.source_language,
        target_language=g.target_language,
        preferred_translation=g.preferred_translation,
        category=g.category,
        status=g.status,
        proposed_by=g.proposed_by,
        approved_by=g.approved_by,
    )


async def _get(session: AsyncSession, org_id: uuid.UUID, entry_id: uuid.UUID) -> TranslationGlossary:
    g = (
        await session.execute(
            select(TranslationGlossary).where(
                TranslationGlossary.organization_id == org_id, TranslationGlossary.id == entry_id
            )
        )
    ).scalar_one_or_none()
    if g is None:
        raise NotFound("Glossary entry not found")
    return g


@router.get("", response_model=list[GlossaryOut])
async def list_entries(
    user: Translator,
    session: TenantSession,
    status_filter: Annotated[Literal["proposed", "approved"] | None, Query(alias="status")] = None,
    source_language: Language | None = None,
    target_language: Language | None = None,
) -> list[GlossaryOut]:
    stmt = select(TranslationGlossary).where(TranslationGlossary.organization_id == user.org_id)
    if status_filter:
        stmt = stmt.where(TranslationGlossary.status == status_filter)
    if source_language:
        stmt = stmt.where(TranslationGlossary.source_language == source_language)
    if target_language:
        stmt = stmt.where(TranslationGlossary.target_language == target_language)
    rows = (await session.execute(stmt.order_by(TranslationGlossary.term).limit(1000))).scalars()
    return [_out(g) for g in rows]


@router.post("", response_model=GlossaryOut, status_code=status.HTTP_201_CREATED)
async def propose(
    data: GlossaryIn, request: Request, user: Translator, session: TenantSession
) -> GlossaryOut:
    """Anyone who translates can propose; an administrator approves before it is used."""
    exists = (
        await session.execute(
            select(TranslationGlossary.id).where(
                TranslationGlossary.organization_id == user.org_id,
                TranslationGlossary.term == data.term,
                TranslationGlossary.source_language == data.source_language,
                TranslationGlossary.target_language == data.target_language,
            )
        )
    ).first()
    if exists:
        raise Conflict("This term already has an entry for these languages. Edit that entry instead.")
    g = TranslationGlossary(
        organization_id=user.org_id,
        term=data.term,
        source_language=data.source_language,
        target_language=data.target_language,
        preferred_translation=data.preferred_translation,
        category=data.category,
        status="proposed",
        proposed_by=user.id,
    )
    session.add(g)
    await session.flush()
    await _audit(session, request, user, "translation.glossary_propose", g)
    return _out(g)


@router.put("/{entry_id}", response_model=GlossaryOut)
async def edit(
    entry_id: uuid.UUID, data: GlossaryIn, request: Request, user: Translator, session: TenantSession
) -> GlossaryOut:
    """Editing an approved entry needs an administrator, and puts it back to proposed unless they made it."""
    g = await _get(session, user.org_id, entry_id)
    admin = user.has("org:manage")
    if not admin and (g.status == "approved" or g.proposed_by != user.id):
        raise Forbidden("Only an administrator can change this entry.")
    if (data.term, data.source_language, data.target_language) != (
        g.term,
        g.source_language,
        g.target_language,
    ):
        raise AppError("The term and languages cannot change: delete the entry and propose a new one.")
    g.preferred_translation, g.category = data.preferred_translation, data.category
    if admin:
        g.status, g.approved_by = "approved", user.id
    else:
        g.status, g.approved_by = "proposed", None
    await session.flush()
    await _audit(session, request, user, "translation.glossary_edit", g)
    return _out(g)


@router.post("/{entry_id}/approve", response_model=GlossaryOut)
async def approve(
    entry_id: uuid.UUID, request: Request, user: Approver, session: TenantSession
) -> GlossaryOut:
    g = await _get(session, user.org_id, entry_id)
    g.status, g.approved_by = "approved", user.id
    await session.flush()
    await _audit(session, request, user, "translation.glossary_approve", g)
    return _out(g)


@router.delete("/{entry_id}", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
async def delete(entry_id: uuid.UUID, request: Request, user: Translator, session: TenantSession) -> Response:
    g = await _get(session, user.org_id, entry_id)
    if not user.has("org:manage") and (g.status == "approved" or g.proposed_by != user.id):
        raise Forbidden("Only an administrator can delete this entry.")
    await _audit(session, request, user, "translation.glossary_delete", g)
    await session.delete(g)
    await session.flush()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


async def _audit(
    session: AsyncSession, request: Request, user: CurrentUser, action: str, g: TranslationGlossary
) -> None:
    await audit(
        session,
        request=request,
        action=action,
        organization_id=user.org_id,
        actor_user_id=user.id,
        resource_type="translation_glossary",
        resource_id=g.id,
        metadata={"status": g.status, "languages": f"{g.source_language}-{g.target_language}"},
    )
