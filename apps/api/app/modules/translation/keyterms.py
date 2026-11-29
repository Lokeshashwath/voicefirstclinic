"""Words the speech recogniser should expect in one conversation ("key terms", Sarvam: at most 50).

Most useful first: the patient's own medicines and allergies, the clinic's approved glossary terms, the
medicines this clinic prescribes most, then common outpatient medicines by how often they come up. Measured on
golden_speech.json (python -m app.ai.eval speech): an alphabetical list missed Salbutamol and Pantoprazole.

Hints only bias recognition towards these spellings. They never add a word nobody said, and every transcript
is still checked and shown as heard. Names only, nothing else from the record, go to the speech provider,
which already receives the patient's voice for the same turn.
"""

from __future__ import annotations

import time
import uuid
from collections import Counter
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.safety.terms import DEFAULT_KEYTERMS
from app.core.db import utcnow
from app.modules.patients.models import PatientAllergy, PatientMedication
from app.modules.prescriptions.models import Prescription
from app.modules.translation.models import TranslationGlossary, TranslationSession

MAX_KEYTERMS = 50
MAX_TERM_CHARS = 64
CACHE_SECONDS = 120.0
CLINIC_TOP = 15  # the clinic's most prescribed medicines
CLINIC_WINDOW = timedelta(days=180)
CLINIC_SCAN = 300  # newest prescriptions looked at

_cache: dict[uuid.UUID, tuple[float, list[str]]] = {}


def _display(name: str) -> str:
    return name.upper() if len(name) <= 3 else name[:1].upper() + name[1:]


def merge(*groups: list[str]) -> list[str]:
    """Earlier groups first; duplicates (any case) and long phrases dropped; at most MAX_KEYTERMS."""
    out: list[str] = []
    seen: set[str] = set()
    for group in groups:
        for raw in group:
            term = " ".join(raw.split())
            key = term.casefold()
            if not term or key in seen or len(term) > MAX_TERM_CHARS or len(term.split()) > 4:
                continue
            seen.add(key)
            out.append(term)
            if len(out) == MAX_KEYTERMS:
                return out
    return out


async def _patient_terms(session: AsyncSession, ts: TranslationSession) -> list[str]:
    if ts.patient_id is None:
        return []
    org, pid = ts.organization_id, ts.patient_id
    allergies = await session.scalars(
        select(PatientAllergy.substance_text).where(
            PatientAllergy.organization_id == org,
            PatientAllergy.patient_id == pid,
            PatientAllergy.deleted_at.is_(None),
            PatientAllergy.clinical_status == "active",
        )
    )
    medicines = await session.scalars(
        select(PatientMedication.name_text).where(
            PatientMedication.organization_id == org,
            PatientMedication.patient_id == pid,
            PatientMedication.deleted_at.is_(None),
            PatientMedication.status == "active",
        )
    )
    return [*medicines, *allergies]


async def _glossary_terms(session: AsyncSession, ts: TranslationSession) -> list[str]:
    languages = {ts.doctor_language, ts.patient_language} - {None}
    rows = await session.scalars(
        select(TranslationGlossary.term)
        .where(
            TranslationGlossary.organization_id == ts.organization_id,
            TranslationGlossary.status == "approved",
            TranslationGlossary.source_language.in_(languages),
        )
        .order_by(TranslationGlossary.updated_at.desc())
        .limit(MAX_KEYTERMS)
    )
    return list(rows)


async def _clinic_terms(session: AsyncSession, ts: TranslationSession) -> list[str]:
    rows = await session.scalars(
        select(Prescription.content)
        .where(
            Prescription.organization_id == ts.organization_id,
            Prescription.status != "rejected",
            Prescription.created_at >= utcnow() - CLINIC_WINDOW,
        )
        .order_by(Prescription.created_at.desc())
        .limit(CLINIC_SCAN)
    )
    counts: Counter[str] = Counter()
    for content in rows:
        for item in (content or {}).get("items") or []:
            name = item.get("brand_name") or item.get("generic_name")
            if isinstance(name, str) and name.strip():
                counts[_display(name.strip())] += 1
    return [name for name, _ in counts.most_common(CLINIC_TOP)]


async def keyterms_for(session: AsyncSession, ts: TranslationSession) -> list[str]:
    """The conversation's hint list (cached briefly: one lookup serves many turns)."""
    now = time.monotonic()
    hit = _cache.get(ts.id)
    if hit and hit[0] > now:
        return hit[1]
    terms = merge(
        await _patient_terms(session, ts),
        await _glossary_terms(session, ts),
        await _clinic_terms(session, ts),
        DEFAULT_KEYTERMS,
    )
    if len(_cache) > 2000:  # bounded: drop expired entries
        for key in [k for k, (exp, _) in _cache.items() if exp <= now]:
            del _cache[key]
    _cache[ts.id] = (now + CACHE_SECONDS, terms)
    return terms
