"""The only inputs a discharge summary may use, each with a short citable ID.

E1 the admission record · C<n> recorded conditions · N<n>.<m> items of approved consultation notes ·
R<n>.<m> items of approved prescriptions · D<n> the doctor's discharge dictation.
Notes and prescriptions count when they belong to the admission, or were made during it.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import timefmt
from app.core.db import utcnow
from app.modules.consultations.models import Consultation, Encounter
from app.modules.discharge.schemas import DDictation, SourceRef
from app.modules.patients.models import PatientCondition
from app.modules.prescriptions.models import Prescription
from app.modules.prescriptions.schemas import RxContent
from app.modules.prescriptions.service import directions, display_name
from app.modules.scribe.models import ClinicalNote
from app.modules.scribe.schemas import SECTIONS as NOTE_SECTIONS

NOTE_LABEL = dict(NOTE_SECTIONS)


@dataclass(frozen=True)
class Source:
    sid: str
    ref: SourceRef
    text: str


def fmt(dt: datetime | None, tz: ZoneInfo) -> str:
    """Local time with its zone label, e.g. "26 Nov 2026 09:30 IST" (never bare UTC)."""
    return timefmt.fmt(dt, tz)


def encounter_text(enc: Encounter, tz: ZoneInfo) -> str:
    parts = [f"Admitted on {fmt(enc.admitted_at, tz)}."]
    if enc.ward_bed:
        parts.append(f"Ward/bed: {enc.ward_bed}.")
    if enc.admission_reason:
        parts.append(f"Reason for admission: {enc.admission_reason}.")
    if enc.admission_diagnosis_text:
        parts.append(f"Admission diagnosis: {enc.admission_diagnosis_text}.")
    if enc.discharged_at:
        parts.append(f"Discharged on {fmt(enc.discharged_at, tz)}.")
    if enc.discharge_condition:
        parts.append(f"Condition at discharge: {enc.discharge_condition}.")
    return " ".join(parts)


async def gather(
    session: AsyncSession, org_id: uuid.UUID, enc: Encounter, dictations: list[DDictation], tz: ZoneInfo
) -> dict[str, Source]:
    sources: dict[str, Source] = {}

    def add(sid: str, ref: SourceRef, text: str) -> None:
        sources[sid] = Source(sid, ref, text)

    add("E1", SourceRef(type="encounter", id=str(enc.id), label="Admission record"), encounter_text(enc, tz))
    start = enc.admitted_at
    end = enc.discharged_at or utcnow()

    conditions = (
        (
            await session.execute(
                select(PatientCondition)
                .where(
                    PatientCondition.organization_id == org_id,
                    PatientCondition.patient_id == enc.patient_id,
                    PatientCondition.verification_status.not_in(("refuted", "entered_in_error")),
                    PatientCondition.deleted_at.is_(None),
                )
                .order_by(PatientCondition.created_at)
            )
        )
        .scalars()
        .all()
    )
    for i, c in enumerate(conditions, start=1):
        add(
            f"C{i}",
            SourceRef(type="condition", id=str(c.id), label=f"Condition: {c.display_text}"),
            f"{c.display_text} ({c.clinical_status})",
        )

    in_window = Consultation.encounter_id == enc.id
    if start is not None:
        in_window = or_(in_window, Consultation.started_at.between(start, end))
    notes = (
        await session.execute(
            select(ClinicalNote, Consultation.started_at)
            .join(Consultation, Consultation.id == ClinicalNote.consultation_id)
            .where(
                ClinicalNote.organization_id == org_id,
                ClinicalNote.patient_id == enc.patient_id,
                ClinicalNote.status == "approved",
                in_window,
            )
            .order_by(Consultation.started_at)
        )
    ).all()
    for n, (note, started) in enumerate(notes, start=1):
        m = 0
        for key, section in (note.content.get("sections") or {}).items():
            for item in section.get("items") or []:
                m += 1
                label = f"Note {fmt(started, tz)[:11]}: {NOTE_LABEL.get(key, key)}"
                add(
                    f"N{n}.{m}",
                    SourceRef(type="clinical_note", id=f"{note.id}#{item.get('id')}", label=label),
                    f"[{NOTE_LABEL.get(key, key)}] {item.get('text', '')}",
                )

    rx_window = Prescription.encounter_id == enc.id
    if start is not None:
        rx_window = or_(rx_window, Prescription.approved_at.between(start, end))
    prescriptions = (
        (
            await session.execute(
                select(Prescription)
                .where(
                    Prescription.organization_id == org_id,
                    Prescription.patient_id == enc.patient_id,
                    Prescription.status == "approved",
                    rx_window,
                )
                .order_by(Prescription.approved_at)
            )
        )
        .scalars()
        .all()
    )
    for r, rx in enumerate(prescriptions, start=1):
        for m, item in enumerate(RxContent.model_validate(rx.content).items, start=1):
            label = f"Prescription {fmt(rx.approved_at, tz)[:11]}"
            add(
                f"R{r}.{m}",
                SourceRef(type="prescription", id=f"{rx.id}#{item.id}", label=label),
                f"{display_name(item)}: {directions(item)}",
            )

    for d, dictation in enumerate(dictations, start=1):
        add(
            f"D{d}",
            SourceRef(type="dictation", id=dictation.id, label="Doctor's discharge dictation"),
            dictation.text,
        )
    return sources
