"""One patient's records as citable documents. Every query is scoped to one organization AND one patient:
history answers never see another patient's data."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.timefmt import fmt
from app.modules.consultations.models import Consultation, Encounter
from app.modules.discharge.models import DischargeSummary
from app.modules.discharge.schemas import SECTIONS as DISCHARGE_SECTIONS
from app.modules.discharge.sources import encounter_text
from app.modules.patients.models import PatientAllergy, PatientCondition, PatientMedication
from app.modules.prescriptions.models import Prescription
from app.modules.prescriptions.schemas import RxContent
from app.modules.prescriptions.service import directions, display_name
from app.modules.scribe.models import ClinicalNote
from app.modules.scribe.schemas import SECTIONS as NOTE_SECTIONS

NOTE_LABEL = dict(NOTE_SECTIONS)
DISCHARGE_LABEL = dict(DISCHARGE_SECTIONS)


@dataclass
class Record:
    id: str  # "<type>:<uuid>"
    type: str  # allergy, condition, medication, clinical_note, prescription, admission, discharge_summary
    title: str
    text: str
    at: datetime | None
    href: str | None = None
    lines: list[tuple[str, str]] = field(default_factory=list)  # (section key, text) for notes


def _day(dt: datetime | None, tz: ZoneInfo) -> str:
    return fmt(dt, tz)[:11] if dt else "date not recorded"


async def patient_records(
    session: AsyncSession, org_id: uuid.UUID, patient_id: uuid.UUID, tz: ZoneInfo
) -> list[Record]:
    records: list[Record] = []
    base = f"/patients/{patient_id}"

    allergies = (
        (
            await session.execute(
                select(PatientAllergy).where(
                    PatientAllergy.organization_id == org_id,
                    PatientAllergy.patient_id == patient_id,
                    PatientAllergy.deleted_at.is_(None),
                )
            )
        )
        .scalars()
        .all()
    )
    for a in allergies:
        reaction = f" Reaction: {a.reaction}." if a.reaction else ""
        records.append(
            Record(
                id=f"allergy:{a.id}",
                type="allergy",
                title=f"Allergy: {a.substance_text}",
                at=a.created_at,
                href=base,
                text=(
                    f"Allergy to {a.substance_text}. Severity: {a.severity}.{reaction} "
                    f"Status: {a.clinical_status}, "
                    f"{a.verification_status}. Recorded {_day(a.created_at, tz)}."
                ),
            )
        )

    conditions = (
        (
            await session.execute(
                select(PatientCondition).where(
                    PatientCondition.organization_id == org_id,
                    PatientCondition.patient_id == patient_id,
                    PatientCondition.deleted_at.is_(None),
                )
            )
        )
        .scalars()
        .all()
    )
    for c in conditions:
        onset = f" Onset {c.onset_date:%d %b %Y}." if c.onset_date else ""
        records.append(
            Record(
                id=f"condition:{c.id}",
                type="condition",
                title=f"Condition: {c.display_text}",
                at=c.created_at,
                href=base,
                text=(
                    f"Condition: {c.display_text}. "
                    f"Status: {c.clinical_status}, {c.verification_status}.{onset}"
                ),
            )
        )

    medications = (
        (
            await session.execute(
                select(PatientMedication).where(
                    PatientMedication.organization_id == org_id,
                    PatientMedication.patient_id == patient_id,
                    PatientMedication.deleted_at.is_(None),
                )
            )
        )
        .scalars()
        .all()
    )
    for m in medications:
        parts = [f"Medication: {m.name_text}."]
        parts += [f"Dose: {m.dose_text}."] if m.dose_text else []
        parts += [f"Frequency: {m.frequency_text}."] if m.frequency_text else []
        parts += [f"Route: {m.route}."] if m.route else []
        parts.append(f"Status: {m.status}. Source: {m.source}.")
        parts += [f"Started {m.start_date:%d %b %Y}."] if m.start_date else []
        parts += [f"Until {m.end_date:%d %b %Y}."] if m.end_date else []
        records.append(
            Record(
                id=f"medication:{m.id}",
                type="medication",
                title=f"Medication: {m.name_text}",
                text=" ".join(parts),
                at=m.created_at,
                href=base,
            )
        )

    notes = (
        await session.execute(
            select(ClinicalNote, Consultation.started_at)
            .join(Consultation, Consultation.id == ClinicalNote.consultation_id)
            .where(
                ClinicalNote.organization_id == org_id,
                ClinicalNote.patient_id == patient_id,
                ClinicalNote.status == "approved",
            )
        )
    ).all()
    for note, started in notes:
        lines = [
            (key, item.get("text", ""))
            for key, section in (note.content.get("sections") or {}).items()
            for item in section.get("items") or []
            if item.get("text")
        ]
        text = "\n".join(f"{NOTE_LABEL.get(k, k)}: {t}" for k, t in lines) or "No documented findings."
        records.append(
            Record(
                id=f"clinical_note:{note.id}",
                type="clinical_note",
                title=f"Consultation note {_day(started, tz)}",
                text=text,
                at=started or note.created_at,
                href=f"/consultations/{note.consultation_id}",
                lines=lines,
            )
        )

    prescriptions = (
        (
            await session.execute(
                select(Prescription).where(
                    Prescription.organization_id == org_id,
                    Prescription.patient_id == patient_id,
                    Prescription.status == "approved",
                )
            )
        )
        .scalars()
        .all()
    )
    for rx in prescriptions:
        content = RxContent.model_validate(rx.content)
        text = "\n".join(f"{display_name(i)}: {directions(i)}" for i in content.items)
        if content.diagnosis_text:
            text += f"\nDiagnosis: {content.diagnosis_text}"
        records.append(
            Record(
                id=f"prescription:{rx.id}",
                type="prescription",
                title=f"Prescription {_day(rx.approved_at, tz)}",
                text=text,
                at=rx.approved_at,
                href=f"/prescriptions/{rx.id}",
            )
        )

    admissions = (
        (
            await session.execute(
                select(Encounter).where(
                    Encounter.organization_id == org_id,
                    Encounter.patient_id == patient_id,
                    Encounter.encounter_type == "inpatient",
                )
            )
        )
        .scalars()
        .all()
    )
    for e in admissions:
        records.append(
            Record(
                id=f"admission:{e.id}",
                type="admission",
                title=f"Admission {_day(e.admitted_at, tz)}",
                text=encounter_text(e, tz),
                at=e.admitted_at,
                href=base,
            )
        )

    summaries = (
        (
            await session.execute(
                select(DischargeSummary).where(
                    DischargeSummary.organization_id == org_id,
                    DischargeSummary.patient_id == patient_id,
                    DischargeSummary.status == "approved",
                )
            )
        )
        .scalars()
        .all()
    )
    for ds in summaries:
        ds_lines = [
            f"{DISCHARGE_LABEL.get(k, k)}: {i.get('text', '')}"
            for k, s in (ds.content.get("sections") or {}).items()
            for i in s.get("items") or []
        ]
        records.append(
            Record(
                id=f"discharge_summary:{ds.id}",
                type="discharge_summary",
                title=f"Discharge summary {_day(ds.approved_at, tz)}",
                text="\n".join(ds_lines),
                at=ds.approved_at,
                href=f"/discharge/{ds.id}",
            )
        )

    records.sort(key=lambda r: r.at or datetime.min.replace(tzinfo=tz), reverse=True)
    return records


# --- retrieval for questions ------------------------------------------------------------------------------

_STOP = {
    "the",
    "and",
    "what",
    "does",
    "this",
    "that",
    "with",
    "for",
    "has",
    "have",
    "was",
    "were",
    "are",
    "any",
    "patient",
    "patients",
    "his",
    "her",
    "their",
    "there",
    "from",
    "last",
    "about",
    "which",
    "when",
    "how",
    "show",
    "tell",
    "give",
    "list",
    "all",
    "summarize",
    "summarise",
    "previous",
    "documented",
    "currently",
}
_INTENTS: list[tuple[re.Pattern[str], dict[str, float]]] = [
    (re.compile(r"medic|drug|tablet|taking|prescri|dose|pill"), {"medication": 4, "prescription": 3}),
    (re.compile(r"allerg"), {"allergy": 6}),
    (
        re.compile(r"diagnos|condition|problem|disease"),
        {"condition": 4, "clinical_note": 2, "discharge_summary": 2},
    ),
    (re.compile(r"consult|visit|seen|note"), {"clinical_note": 4}),
    (re.compile(r"admi|hospital|discharg|inpatient|ward"), {"admission": 4, "discharge_summary": 4}),
    (re.compile(r"investig|test|lab|scan|x-ray|report"), {"clinical_note": 2, "discharge_summary": 2}),
]


def rank(records: list[Record], question: str, limit: int = 12) -> list[Record]:
    """Records relevant to the question, best first. Records that match nothing are not passed on at all."""
    q = question.lower()
    words = {w for w in re.findall(r"[a-z0-9]{3,}", q) if w not in _STOP}
    boosts: dict[str, float] = {}
    for pattern, types in _INTENTS:
        if pattern.search(q):
            for t, b in types.items():
                boosts[t] = max(boosts.get(t, 0), b)
    scored = []
    for position, r in enumerate(records):  # records are newest first
        text = f"{r.title} {r.text}".lower()
        overlap = sum(1 for w in words if w in text)
        score = overlap + boosts.get(r.type, 0)
        if score > 0:
            scored.append((score - position * 0.01, r))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [r for _, r in scored[:limit]]
