"""Catalogue search and matching. Global rows are read-only here; organizations add local entries.

Matching policy (CLINICAL_SAFETY.md rule 7): exact and synonym matches are trusted; a fuzzy match is only
a list of candidates the doctor must choose from. It is never applied automatically.
"""

from __future__ import annotations

import re
import uuid

from sqlalchemy import ColumnElement, Float, String, cast, func, literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Conflict, NotFound
from app.modules.medicines.models import Medicine, build_search_text
from app.modules.medicines.schemas import MatchResult, MedicineCreate, MedicineHit, MedicineOut

DEV_SAMPLE_SOURCE = "dev_sample"
FUZZY_MIN_SCORE = 0.45  # below this a name is "not in the catalogue"; above, candidates for the doctor
MAX_HITS = 25

_SPACES = re.compile(r"\s+")


def normalize_name(text: str) -> str:
    return _SPACES.sub(" ", text.strip().lower())


def _visible(org_id: uuid.UUID) -> ColumnElement[bool]:
    # RLS enforces the same rule; this keeps the query correct even without it (defence in depth).
    return or_(Medicine.organization_id.is_(None), Medicine.organization_id == org_id)


def to_out(row: Medicine) -> MedicineOut:
    return MedicineOut(
        id=row.id,
        generic_name=row.generic_name,
        brand_name=row.brand_name,
        strength=row.strength,
        dosage_form=row.dosage_form,
        route=row.route,
        drug_class=row.drug_class,
        synonyms=list(row.synonyms or []),
        source=row.source,
        is_org_local=row.organization_id is not None,
        unverified_source=row.source == DEV_SAMPLE_SOURCE,
    )


def _matched_on(row: Medicine, q: str) -> str:
    if normalize_name(row.generic_name) == q:
        return "generic"
    if row.brand_name and normalize_name(row.brand_name) == q:
        return "brand"
    if any(normalize_name(s) == q for s in row.synonyms or []):
        return "synonym"
    return "fuzzy"


async def search(session: AsyncSession, org_id: uuid.UUID, q: str, limit: int = 10) -> list[MedicineHit]:
    query = normalize_name(q)
    if len(query) < 2:
        return []
    generic_sim = func.similarity(func.lower(Medicine.generic_name), query)
    # Whole-name similarity ranks first; a word inside a longer name (e.g. "paracetamol" inside the
    # combination "ibuprofen + paracetamol") is weighted down so the plain product comes first.
    score = func.greatest(
        generic_sim,
        func.similarity(func.lower(func.coalesce(Medicine.brand_name, "")), query),
        func.word_similarity(query, Medicine.search_text) * 0.8,
    )
    stmt = (
        select(Medicine, cast(score, Float).label("score"))
        .where(
            _visible(org_id),
            Medicine.is_active.is_(True),
            or_(
                literal(query, String).op("<%")(Medicine.search_text),
                Medicine.search_text.ilike(f"%{query}%"),
            ),
        )
        .order_by(score.desc(), generic_sim.desc(), func.length(Medicine.generic_name), Medicine.strength)
        .limit(min(limit, MAX_HITS))
    )
    rows = (await session.execute(stmt)).all()
    return [
        MedicineHit(**to_out(m).model_dump(), score=round(float(s), 3), matched_on=_matched_on(m, query))
        for m, s in rows
    ]


async def match(session: AsyncSession, org_id: uuid.UUID, name: str) -> MatchResult:
    """Exact (generic or brand) → synonym → fuzzy candidates → none."""
    q = normalize_name(name)
    hits = await search(session, org_id, q, limit=MAX_HITS)
    for kind, wanted in (("exact", ("generic", "brand")), ("synonym", ("synonym",))):
        trusted = [h for h in hits if h.matched_on in wanted]
        if trusted:
            return MatchResult(kind=kind, candidates=trusted)
    fuzzy = [h for h in hits if h.score >= FUZZY_MIN_SCORE][:5]
    return MatchResult(kind="fuzzy" if fuzzy else "none", candidates=fuzzy)


async def get(session: AsyncSession, org_id: uuid.UUID, medicine_id: uuid.UUID) -> Medicine:
    row = (
        await session.execute(select(Medicine).where(Medicine.id == medicine_id, _visible(org_id)))
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("Medicine not found")
    return row


async def create_local(session: AsyncSession, org_id: uuid.UUID, data: MedicineCreate) -> Medicine:
    synonyms = [s.strip() for s in data.synonyms if s.strip()]
    row = Medicine(
        organization_id=org_id,
        generic_name=normalize_name(data.generic_name),
        brand_name=data.brand_name,
        strength=data.strength,
        dosage_form=data.dosage_form.lower(),
        route=data.route.lower(),
        drug_class=data.drug_class.lower() if data.drug_class else None,
        synonyms=synonyms,
        source="org_local",
        search_text=build_search_text(data.generic_name, data.brand_name, synonyms),
    )
    existing = (
        await session.execute(
            select(Medicine.id).where(
                Medicine.organization_id == org_id,
                Medicine.generic_name == row.generic_name,
                Medicine.brand_name.is_not_distinct_from(row.brand_name),
                Medicine.strength.is_not_distinct_from(row.strength),
                Medicine.dosage_form == row.dosage_form,
            )
        )
    ).scalar_one_or_none()
    if existing:
        raise Conflict("This medicine is already in your organization's catalogue.")
    session.add(row)
    await session.flush()
    return row


async def global_lexicon_names(session: AsyncSession) -> set[str]:
    """Generic, brand and synonym names of the global catalogue (for the translation term guard)."""
    rows = (
        await session.execute(
            select(Medicine.generic_name, Medicine.brand_name, Medicine.synonyms).where(
                Medicine.organization_id.is_(None), Medicine.is_active.is_(True)
            )
        )
    ).all()
    names: set[str] = set()
    for generic, brand, synonyms in rows:
        names.update(n.lower() for n in [generic, brand, *(synonyms or [])] if n and len(n) >= 3)
    return names
