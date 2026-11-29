"""Consultations: encounter + linked capture session + consent + lifecycle.

Speech is captured through a translation session linked 1:1 to the consultation. When doctor and patient
share a language the session runs in 'transcribe' mode (scribe only: no translation, no speech output).
"""

from __future__ import annotations

import uuid
from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import utcnow
from app.core.errors import Conflict, NotFound
from app.core.tenancy import TenantRepository
from app.modules.consent import service as consent
from app.modules.consent.service import ConsentRequired
from app.modules.consultations.models import Consultation, Encounter
from app.modules.consultations.schemas import ConsultationCreate, ConsultationOut, NoteBrief, PatientBrief
from app.modules.patients.models import Patient, PatientAllergy
from app.modules.patients.service import PatientRepository, age_years, full_name
from app.modules.scribe.models import ClinicalNote
from app.modules.translation.models import TranslationSession
from app.modules.users.departments import department_of

CAPTURE_CONSENT: list[consent.Purpose] = ["audio_recording", "ai_processing"]


class ConsultationRepository(TenantRepository[Consultation]):
    model = Consultation


async def get(
    session: AsyncSession, org_id: uuid.UUID, consultation_id: uuid.UUID, *, for_update: bool = False
) -> Consultation:
    row = await ConsultationRepository(session, org_id).get(consultation_id, for_update=for_update)
    if row is None:
        raise NotFound("Consultation not found")
    return row


async def create(
    session: AsyncSession, org_id: uuid.UUID, user_id: uuid.UUID, data: ConsultationCreate
) -> Consultation:
    patient = await PatientRepository(session, org_id).get(data.patient_id)
    if patient is None:
        raise NotFound("Patient not found")
    encounter = Encounter(
        organization_id=org_id,
        patient_id=patient.id,
        encounter_type="outpatient",
        status="in_progress",
        attending_user_id=user_id,
        department_id=await department_of(session, user_id),
    )
    session.add(encounter)
    await session.flush()
    translate = data.doctor_language != data.patient_language
    consultation = Consultation(
        organization_id=org_id,
        patient_id=patient.id,
        encounter_id=encounter.id,
        doctor_user_id=user_id,
        status="scheduled",
        features=["scribe", "translation"] if translate else ["scribe"],
        doctor_language=data.doctor_language,
        patient_language=data.patient_language,
        reason=data.reason,
        created_by=user_id,
    )
    session.add(consultation)
    await session.flush()
    ts = TranslationSession(
        organization_id=org_id,
        created_by=user_id,
        patient_id=patient.id,
        consultation_id=consultation.id,
        mode="translate" if translate else "transcribe",
        title="Consultation",
        doctor_language=data.doctor_language,
        patient_language=None if data.auto_detect and translate else data.patient_language,
        auto_detect=data.auto_detect and translate,
        status="paused",  # capture is locked until consent + start
        started_at=utcnow(),
    )
    session.add(ts)
    await session.flush()
    consultation.translation_session_id = ts.id
    await session.flush()
    return consultation


async def missing_consent(session: AsyncSession, c: Consultation) -> list[str]:
    return await consent.missing_purposes(
        session, organization_id=c.organization_id, purposes=CAPTURE_CONSENT, consultation_id=c.id
    )


async def record_consent(
    session: AsyncSession,
    c: Consultation,
    user_id: uuid.UUID,
    *,
    granted: bool,
    method: str,
    language: str,
    witness: str | None,
) -> None:
    await consent.record(
        session,
        organization_id=c.organization_id,
        captured_by=user_id,
        purposes=CAPTURE_CONSENT,
        granted=granted,
        method=method,
        language_presented=language,
        consultation_id=c.id,
        translation_session_id=c.translation_session_id,
        patient_id=c.patient_id,
        witness_name=witness,
    )


async def _session_of(session: AsyncSession, c: Consultation) -> TranslationSession | None:
    if c.translation_session_id is None:
        return None
    return await session.get(TranslationSession, c.translation_session_id, with_for_update=True)


async def transition(
    session: AsyncSession, c: Consultation, action: Literal["start", "pause", "resume", "stop"]
) -> None:
    ts = await _session_of(session, c)
    if c.status in ("completed", "cancelled"):
        raise Conflict("This consultation has ended.")
    if action == "start":
        if c.status != "scheduled":
            raise Conflict("The consultation has already started.")
        missing = await missing_consent(session, c)
        if missing:
            raise ConsentRequired("Record the patient's consent before starting.", extra={"missing": missing})
        c.status, c.started_at = "in_progress", utcnow()
        if ts:
            ts.status = "active"
    elif action == "pause":
        if c.status != "in_progress":
            raise Conflict("Only an active consultation can be paused.")
        c.status = "paused"
        if ts:
            ts.status = "paused"
    elif action == "resume":
        if c.status != "paused":
            raise Conflict("Only a paused consultation can be resumed.")
        c.status = "in_progress"
        if ts:
            ts.status = "active"
    else:  # stop
        if c.status == "scheduled":
            raise Conflict("The consultation was never started.")
        c.status, c.ended_at = "completed", utcnow()
        if ts:
            ts.status, ts.ended_at = "ended", utcnow()
        encounter = await session.get(Encounter, c.encounter_id)
        if encounter:
            encounter.status = "finished"


async def patient_brief(
    session: AsyncSession, org_id: uuid.UUID, patient_id: uuid.UUID
) -> PatientBrief | None:
    p = await session.get(Patient, patient_id)
    if p is None or p.organization_id != org_id:
        return None
    allergies = (
        await session.execute(
            select(PatientAllergy.substance_text, PatientAllergy.severity).where(
                PatientAllergy.organization_id == org_id,
                PatientAllergy.patient_id == patient_id,
                PatientAllergy.deleted_at.is_(None),
                PatientAllergy.clinical_status == "active",
                PatientAllergy.verification_status != "refuted",
            )
        )
    ).all()
    years, _ = age_years(p)
    return PatientBrief(
        id=p.id,
        mrn=p.mrn,
        full_name=full_name(p),
        age_years=years,
        gender=p.gender,
        date_of_birth=p.date_of_birth,
        preferred_language=p.preferred_language,
        allergies=[f"{s} ({sev})" if sev != "unknown" else s for s, sev in allergies],
    )


async def to_out(session: AsyncSession, c: Consultation, *, detail: bool = False) -> ConsultationOut:
    out = ConsultationOut(
        id=c.id,
        patient_id=c.patient_id,
        encounter_id=c.encounter_id,
        doctor_user_id=c.doctor_user_id,
        translation_session_id=c.translation_session_id,
        status=c.status,
        features=list(c.features),
        doctor_language=c.doctor_language,
        patient_language=c.patient_language,
        reason=c.reason,
        started_at=c.started_at,
        ended_at=c.ended_at,
        created_at=c.created_at,
    )
    if detail:
        out.consent_missing = await missing_consent(session, c)
        out.patient = await patient_brief(session, c.organization_id, c.patient_id)
        notes = (
            (
                await session.execute(
                    select(ClinicalNote)
                    .where(
                        ClinicalNote.organization_id == c.organization_id,
                        ClinicalNote.consultation_id == c.id,
                    )
                    .order_by(ClinicalNote.created_at)
                )
            )
            .scalars()
            .all()
        )
        out.notes = [
            NoteBrief(
                id=n.id,
                status=n.status,
                generation_status=n.generation_status,
                current_version=n.current_version,
                created_at=n.created_at,
            )
            for n in notes
        ]
    return out
