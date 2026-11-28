"""Domain records -> canonical model. The only place the integration engine reads clinical tables."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import decrypt_str
from app.core.db import utcnow
from app.integrations.canonical import (
    CanonicalClinicalDocument,
    CanonicalMedicationRequest,
    CanonicalPatient,
    CanonicalPractitioner,
    CanonicalSection,
    DocType,
    Identifier,
)
from app.modules.consultations.models import Consultation
from app.modules.discharge import service as discharge_service
from app.modules.discharge.models import DischargeSummary
from app.modules.discharge.schemas import SECTIONS as DISCHARGE_SECTIONS
from app.modules.documents.models import MedicalDocument
from app.modules.patients.models import Patient, PatientIdentifier
from app.modules.prescriptions import service as rx_service
from app.modules.prescriptions.models import Prescription
from app.modules.scribe import service as scribe_service
from app.modules.scribe.models import ClinicalNote
from app.modules.scribe.schemas import SECTIONS as NOTE_SECTIONS
from app.modules.scribe.schemas import ScribeDraft
from app.modules.users.models import Doctor, User
from app.storage.objects import get_decrypted

MRN_SYSTEM = "urn:clinicalcopilot:mrn"


def ehr_system(connection_id: uuid.UUID) -> str:
    return f"ehr:{connection_id}"


async def patient_canonical(session: AsyncSession, patient: Patient) -> CanonicalPatient:
    idents = [Identifier(system=f"{MRN_SYSTEM}:{patient.organization_id}", value=patient.mrn)]
    rows = (
        await session.execute(
            select(PatientIdentifier).where(
                PatientIdentifier.organization_id == patient.organization_id,
                PatientIdentifier.patient_id == patient.id,
            )
        )
    ).scalars()
    for row in rows:
        if row.system in ("abha_number", "abha_address"):
            value = decrypt_str(row.value_enc)
            if value:
                idents.append(Identifier(system=row.system, value=value))
    return CanonicalPatient(
        identifiers=idents,
        given_name=patient.given_name,
        family_name=patient.family_name,
        birth_date=patient.date_of_birth,
        gender=patient.gender,
        source="local",
    )


async def external_patient_id(
    session: AsyncSession, org_id: uuid.UUID, patient_id: uuid.UUID, connection_id: uuid.UUID
) -> str | None:
    """The patient's id in this EHR, if a user has linked or imported them."""
    row = (
        await session.execute(
            select(PatientIdentifier.value_enc).where(
                PatientIdentifier.organization_id == org_id,
                PatientIdentifier.patient_id == patient_id,
                PatientIdentifier.system == ehr_system(connection_id),
            )
        )
    ).scalar_one_or_none()
    return decrypt_str(row) if row else None


async def _author(session: AsyncSession, user_id: uuid.UUID) -> CanonicalPractitioner:
    user = await session.get(User, user_id)
    reg = (
        await session.execute(select(Doctor.registration_number).where(Doctor.user_id == user_id))
    ).scalar_one_or_none()
    return CanonicalPractitioner(name=user.full_name if user else "Unknown", registration_number=reg)


async def _pdf(
    session: AsyncSession, document_id: uuid.UUID | None, render: Callable[[], Awaitable[bytes]]
) -> bytes:
    """The PDF stored at approval (the exact signed artifact); rendered again only if it is missing."""
    if document_id is not None:
        stored = await session.get(MedicalDocument, document_id)
        if stored is not None and stored.deleted_at is None:
            return await get_decrypted(stored.storage_key, stored.wrapped_key)
    return await render()


class NotSyncable(Exception):
    """The local record cannot be sent (not approved, or gone): a permanent, actionable failure."""


async def document_canonical(
    session: AsyncSession, doc_type: DocType, doc_id: uuid.UUID, version: int, *, with_pdf: bool
) -> tuple[CanonicalClinicalDocument, uuid.UUID]:
    """Returns the canonical document and the local patient id. Only the approved version is sent."""
    if doc_type == "clinical_note":
        note = await session.get(ClinicalNote, doc_id)
        if note is None or note.status != "approved" or note.approved_at is None:
            raise NotSyncable("The note is no longer approved.")
        if note.current_version != version:
            raise NotSyncable("The note has changed since this sync was queued.")
        draft = ScribeDraft.model_validate(note.content).normalized()
        sections = [
            CanonicalSection(key=k, title=t, lines=[i.text for i in draft.sections[k].items])  # type: ignore[index]
            for k, t in NOTE_SECTIONS
        ]
        c = await session.get(Consultation, note.consultation_id)
        when = (c.started_at or c.created_at) if c else note.created_at
        amends = await session.get(ClinicalNote, note.amends_note_id) if note.amends_note_id else None
        patient_id, author_id, title = (
            note.patient_id,
            note.author_user_id,
            f"Consultation note {when:%d %b %Y}",
        )
        approved_at, created_at, language, ai = (
            note.approved_at,
            note.created_at,
            note.language,
            note.ai_generated,
        )
        amends_ref = f"{amends.id}:v{amends.current_version}" if amends else None
        meds: list[CanonicalMedicationRequest] = []
        pdf = (
            await _pdf(session, note.pdf_document_id, lambda: scribe_service.render_pdf(session, note))
            if with_pdf
            else None
        )
    elif doc_type == "prescription":
        rx = await session.get(Prescription, doc_id)
        if rx is None or rx.status != "approved" or rx.approved_at is None:
            raise NotSyncable("The prescription is no longer approved.")
        if rx.current_version != version:
            raise NotSyncable("The prescription has changed since this sync was queued.")
        content = rx_service.content_of(rx)
        meds = [
            CanonicalMedicationRequest(
                item_id=i.id,
                name=rx_service.display_name(i),
                generic_name=i.generic_name,
                strength=i.strength,
                dosage_form=i.dosage_form,
                route=i.route,
                dose_value=i.dose_value,
                dose_unit=i.dose_unit,
                frequency_code=i.frequency_code,
                per_day=i.per_day,
                as_needed=i.as_needed,
                duration_value=i.duration_value,
                duration_unit=i.duration_unit,
                quantity=i.quantity,
                instructions=i.instructions,
                directions_text=rx_service.directions(i) or i.medicine_name_text,
            )
            for i in content.items
        ]
        sections = [
            CanonicalSection(
                key="diagnosis",
                title="Diagnosis",
                lines=[content.diagnosis_text] if content.diagnosis_text else [],
            ),
            CanonicalSection(
                key="medications", title="Medications", lines=[f"{m.name}: {m.directions_text}" for m in meds]
            ),
            CanonicalSection(
                key="instructions",
                title="Instructions",
                lines=[content.general_instructions] if content.general_instructions else [],
            ),
            CanonicalSection(
                key="follow_up",
                title="Follow-up",
                lines=[content.follow_up_text] if content.follow_up_text else [],
            ),
        ]
        amends_rx = (
            await session.get(Prescription, rx.amends_prescription_id) if rx.amends_prescription_id else None
        )
        patient_id, author_id = rx.patient_id, rx.signed_by or rx.author_user_id
        title, approved_at, created_at = (
            f"Prescription {rx.approved_at:%d %b %Y}",
            rx.approved_at,
            rx.created_at,
        )
        language, ai = "en", bool(content.dictations)
        amends_ref = f"{amends_rx.id}:v{amends_rx.current_version}" if amends_rx else None
        pdf = (
            await _pdf(session, rx.pdf_document_id, lambda: rx_service.render_pdf(session, rx))
            if with_pdf
            else None
        )
    else:
        ds = await session.get(DischargeSummary, doc_id)
        if ds is None or ds.status != "approved" or ds.approved_at is None:
            raise NotSyncable("The discharge summary is no longer approved.")
        if ds.current_version != version:
            raise NotSyncable("The discharge summary has changed since this sync was queued.")
        d = discharge_service.draft_of(ds)
        sections = [
            CanonicalSection(
                key=k, title=t, lines=[i.text for i in (d.sections[k].items if k in d.sections else [])]
            )
            for k, t in DISCHARGE_SECTIONS
        ]
        amends_ds = await session.get(DischargeSummary, ds.amends_id) if ds.amends_id else None
        patient_id, author_id = ds.patient_id, ds.signed_by or ds.author_user_id
        title, approved_at, created_at = (
            f"Discharge summary {ds.approved_at:%d %b %Y}",
            ds.approved_at,
            ds.created_at,
        )
        language, ai, meds = "en", bool(ds.ai_meta), []
        amends_ref = f"{amends_ds.id}:v{amends_ds.current_version}" if amends_ds else None
        pdf = (
            await _pdf(session, ds.pdf_document_id, lambda: discharge_service.render_pdf(session, ds))
            if with_pdf
            else None
        )

    patient = await session.get(Patient, patient_id)
    if patient is None or patient.deleted_at is not None:
        raise NotSyncable("The patient record is no longer available.")
    doc = CanonicalClinicalDocument(
        doc_type=doc_type,
        local_id=str(doc_id),
        version=version,
        title=title,
        status="approved",
        language=language,
        patient=await patient_canonical(session, patient),
        patient_local_id=str(patient.id),
        author=await _author(session, author_id),
        approved_at=approved_at or utcnow(),
        created_at=created_at,
        sections=sections,
        medication_requests=meds,
        amends_ref=amends_ref,
        ai_assisted=ai,
        pdf=pdf,
    )
    return doc, patient.id
