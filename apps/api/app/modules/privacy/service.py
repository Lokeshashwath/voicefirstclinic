"""Deletion execution, the patient data export (DPDP access request) and retention purges.

What a deletion request can remove (scope):
- ``audio``: stored recordings are deleted from object storage.
- ``transcripts``: transcript and translation text is replaced by a redaction marker.
- ``documents``: stored files (PDFs, uploads) are deleted and their data keys destroyed (crypto-shredding).
- ``identity``: demographics and contact details are removed, identifiers deleted, the record anonymized.
Signed clinical documents (notes, prescriptions, discharge summaries) and the audit trail are kept: medical
records have statutory retention periods, which a deletion request cannot override (see docs/compliance).
"""

from __future__ import annotations

import hashlib
import io
import json
import uuid
import zipfile
from datetime import timedelta
from typing import Any

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import decrypt_json, decrypt_str
from app.core.db import utcnow
from app.modules.discharge.models import DischargeSummary
from app.modules.documents.models import MedicalDocument
from app.modules.organizations.models import Organization
from app.modules.patients.models import (
    Patient,
    PatientAllergy,
    PatientCondition,
    PatientIdentifier,
    PatientMedication,
)
from app.modules.prescriptions.models import Prescription
from app.modules.privacy.models import DataDeletionRequest
from app.modules.scribe.models import ClinicalNote
from app.modules.translation.models import AudioSession, Transcript, Translation, TranslationSession
from app.storage.objects import get_decrypted, get_store

REDACTED = "[deleted at the patient's request]"
SCOPES = ("audio", "transcripts", "documents", "identity")


def _canonical(data: dict[str, Any]) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), default=str)


async def execute_deletion(
    session: AsyncSession, req: DataDeletionRequest, executed_by: uuid.UUID
) -> dict[str, Any]:
    org_id, pid = req.organization_id, req.patient_id
    counts: dict[str, int] = {}
    session_ids = select(TranslationSession.id).where(
        TranslationSession.organization_id == org_id, TranslationSession.patient_id == pid
    )
    if req.scope.get("audio"):
        rows = (
            await session.execute(
                select(AudioSession).where(
                    AudioSession.organization_id == org_id,
                    AudioSession.translation_session_id.in_(session_ids),
                    AudioSession.storage_key.is_not(None),
                )
            )
        ).scalars()
        n = 0
        for audio in rows:
            await get_store().delete(str(audio.storage_key))
            audio.storage_key = None
            n += 1
        counts["audio_files_deleted"] = n
    if req.scope.get("transcripts"):
        t = await session.execute(
            update(Transcript)
            .where(Transcript.organization_id == org_id, Transcript.translation_session_id.in_(session_ids))
            .values(text=REDACTED, corrected_text=None, word_confidences=None)
        )
        tr = await session.execute(
            update(Translation)
            .where(
                Translation.organization_id == org_id,
                Translation.transcript_id.in_(
                    select(Transcript.id).where(Transcript.translation_session_id.in_(session_ids))
                ),
            )
            .values(translated_text=REDACTED, corrected_text=None)
        )
        counts["transcripts_redacted"] = int(t.rowcount or 0)  # type: ignore[attr-defined]
        counts["translations_redacted"] = int(tr.rowcount or 0)  # type: ignore[attr-defined]
    if req.scope.get("documents"):
        docs = (
            await session.execute(
                select(MedicalDocument).where(
                    MedicalDocument.organization_id == org_id,
                    MedicalDocument.patient_id == pid,
                    MedicalDocument.deleted_at.is_(None),
                )
            )
        ).scalars()
        n = 0
        for doc in docs:
            await get_store().delete(doc.storage_key)
            doc.wrapped_key = b"\x00"  # the data key is destroyed: any copy of the ciphertext is unreadable
            doc.deleted_at = utcnow()
            n += 1
        counts["documents_shredded"] = n
    if req.scope.get("identity"):
        p = await session.get(Patient, pid)
        assert p is not None
        p.given_name, p.family_name, p.full_name_search = "Deleted", "patient", "deleted patient"
        p.date_of_birth = None
        p.age_reported_years = None
        p.phone_enc = p.phone_hash = p.email_enc = p.email_hash = None
        p.address_enc = p.emergency_contact_enc = None
        p.medical_history_summary = None
        p.deleted_at = p.deleted_at or utcnow()
        r = await session.execute(
            delete(PatientIdentifier).where(
                PatientIdentifier.organization_id == org_id, PatientIdentifier.patient_id == pid
            )
        )
        counts["identifiers_deleted"] = int(r.rowcount or 0)  # type: ignore[attr-defined]
        counts["identity_anonymized"] = 1
    now = utcnow()
    body = {
        "request_id": str(req.id),
        "organization_id": str(org_id),
        "patient_id": str(pid),
        "scope": sorted(k for k in SCOPES if req.scope.get(k)),
        "counts": counts,
        "requested_by": str(req.requested_by),
        "approved_by": str(executed_by),
        "executed_at": now.isoformat(),
        "retained": "Signed clinical documents and the audit trail (statutory retention).",
    }
    certificate = {**body, "sha256": hashlib.sha256(_canonical(body).encode()).hexdigest()}
    req.status, req.approved_by, req.executed_at, req.certificate = "executed", executed_by, now, certificate
    return certificate


async def export_patient(session: AsyncSession, org_id: uuid.UUID, patient: Patient) -> bytes:
    """DPDP access request: a ZIP with data.json (everything held about the patient) and the approved PDFs."""
    org = await session.get(Organization, org_id)
    contact = (org.settings or {}).get("grievance_contact") if org else None

    def facts(rows: Any, fields: list[str]) -> list[dict[str, Any]]:
        return [{f: getattr(r, f) for f in fields} for r in rows]

    allergies = (
        await session.execute(
            select(PatientAllergy).where(
                PatientAllergy.organization_id == org_id,
                PatientAllergy.patient_id == patient.id,
                PatientAllergy.deleted_at.is_(None),
            )
        )
    ).scalars()
    conditions = (
        await session.execute(
            select(PatientCondition).where(
                PatientCondition.organization_id == org_id,
                PatientCondition.patient_id == patient.id,
                PatientCondition.deleted_at.is_(None),
            )
        )
    ).scalars()
    meds = (
        await session.execute(
            select(PatientMedication).where(
                PatientMedication.organization_id == org_id,
                PatientMedication.patient_id == patient.id,
                PatientMedication.deleted_at.is_(None),
            )
        )
    ).scalars()
    notes = (
        await session.execute(
            select(ClinicalNote).where(
                ClinicalNote.organization_id == org_id,
                ClinicalNote.patient_id == patient.id,
                ClinicalNote.status == "approved",
            )
        )
    ).scalars()
    rxs = (
        await session.execute(
            select(Prescription).where(
                Prescription.organization_id == org_id,
                Prescription.patient_id == patient.id,
                Prescription.status == "approved",
            )
        )
    ).scalars()
    dss = (
        await session.execute(
            select(DischargeSummary).where(
                DischargeSummary.organization_id == org_id,
                DischargeSummary.patient_id == patient.id,
                DischargeSummary.status == "approved",
            )
        )
    ).scalars()
    docs = list(
        (
            await session.execute(
                select(MedicalDocument).where(
                    MedicalDocument.organization_id == org_id,
                    MedicalDocument.patient_id == patient.id,
                    MedicalDocument.deleted_at.is_(None),
                )
            )
        ).scalars()
    )
    sessions = (
        await session.execute(
            select(func.count())
            .select_from(TranslationSession)
            .where(TranslationSession.organization_id == org_id, TranslationSession.patient_id == patient.id)
        )
    ).scalar_one()

    data = {
        "generated_at": utcnow().isoformat(),
        "organization": org.name if org else None,
        "grievance_contact": contact,
        "patient": {
            "mrn": patient.mrn,
            "given_name": patient.given_name,
            "family_name": patient.family_name,
            "date_of_birth": patient.date_of_birth,
            "gender": patient.gender,
            "phone": decrypt_str(patient.phone_enc),
            "email": decrypt_str(patient.email_enc),
            "address": decrypt_json(patient.address_enc),
            "preferred_language": patient.preferred_language,
            "registered_at": patient.created_at,
        },
        "allergies": facts(
            allergies, ["substance_text", "reaction", "severity", "clinical_status", "source", "created_at"]
        ),
        "conditions": facts(
            conditions, ["display_text", "clinical_status", "onset_date", "source", "created_at"]
        ),
        "medications": facts(
            meds, ["name_text", "dose_text", "frequency_text", "status", "start_date", "end_date", "source"]
        ),
        "clinical_notes": [
            {"approved_at": n.approved_at, "version": n.current_version, "content": n.content} for n in notes
        ],
        "prescriptions": [
            {"approved_at": r.approved_at, "version": r.current_version, "items": r.content.get("items", [])}
            for r in rxs
        ],
        "discharge_summaries": [
            {"approved_at": d.approved_at, "version": d.current_version, "content": d.content} for d in dss
        ],
        "documents": [
            {
                "title": d.title,
                "type": d.document_type,
                "created_at": d.created_at,
                "file": f"documents/{d.id}.pdf",
            }
            for d in docs
        ],
        "conversation_sessions": int(sessions),
        "note": "Audio is not kept beyond the retention period. The access log is available on request.",
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("data.json", json.dumps(data, indent=2, ensure_ascii=False, default=str))
        for d in docs:
            if d.mime_type == "application/pdf":
                z.writestr(f"documents/{d.id}.pdf", await get_decrypted(d.storage_key, d.wrapped_key))
    return buf.getvalue()


async def purge_retention(session: AsyncSession, org_id: uuid.UUID) -> dict[str, int]:
    """Delete what has outlived the organization's retention settings. Returns counts for the report."""
    org = await session.get(Organization, org_id)
    assert org is not None
    counts: dict[str, int] = {}
    now = utcnow()
    audio_cutoff = now - timedelta(days=org.audio_retention_days)
    rows = (
        await session.execute(
            select(AudioSession).where(
                AudioSession.organization_id == org_id,
                AudioSession.storage_key.is_not(None),
                AudioSession.created_at < audio_cutoff,
            )
        )
    ).scalars()
    n = 0
    for audio in rows:
        await get_store().delete(str(audio.storage_key))
        audio.storage_key = None
        n += 1
    counts["audio_files_deleted"] = n
    staged_days = int((org.settings or {}).get("staged_records_retention_days", 90))
    # Plain SQL: the clinical core never imports the integration engine (import-linter contract).
    r = await session.execute(
        text(
            "DELETE FROM external_records WHERE organization_id = :o AND status IN ('rejected', 'linked') "
            "AND fetched_at < :cutoff"
        ),
        {"o": org_id, "cutoff": now - timedelta(days=staged_days)},
    )
    counts["staged_records_deleted"] = int(r.rowcount or 0)  # type: ignore[attr-defined]
    return counts
