"""Merge a duplicate patient record into the record to keep (Phase 1 follow-up).

What a merge does, in one transaction:
- Every row that points at the duplicate (consultations, encounters, notes, prescriptions, discharge
  summaries, documents, consents, allergies, conditions, medications, identifiers, translation sessions,
  privacy requests, staged EHR records) is re-pointed to the kept record. Tables are found from the schema,
  so a new table with a ``patient_id`` foreign key is included automatically.
- The duplicate's MRN is added to the kept record as an identifier, so old paperwork still finds the patient.
- A legal hold on either record stays on the kept record.
- The duplicate is marked ``merged_into_patient_id`` and hidden (soft-deleted). It is never anonymized or
  removed; GET on it answers 410 with the kept record's id.

What it never does: change demographics (staff edit the kept record if the duplicate held better details),
rewrite signed documents (an approved PDF keeps the name it was signed with) or touch the audit log (history
stays attached to the ids it was recorded against). A merge is not undone automatically.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import Table, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import blind_index, encrypt_str
from app.core.db import Base, utcnow
from app.core.errors import AppError, Conflict, NotFound
from app.modules.patients.models import Patient, PatientIdentifier
from app.modules.privacy.models import DataDeletionRequest

MERGED_MRN_SYSTEM = "urn:clinicalcopilot:merged-mrn"
_SKIP = {"patients", "audit_logs"}


class PatientMerged(AppError):
    status_code, code, title = 410, "patient_merged", "This record was merged into another patient"


@dataclass(frozen=True)
class MergeResult:
    kept: Patient
    moved: dict[str, int]


def _patient_tables() -> list[Table]:
    """Tables with a ``patient_id`` foreign key to patients.id (from the loaded metadata)."""
    found = []
    for table in Base.metadata.sorted_tables:
        if table.name in _SKIP or "patient_id" not in table.c:
            continue
        if any(fk.column.table.name == "patients" for fk in table.c.patient_id.foreign_keys):
            found.append(table)
    return found


async def merge(
    session: AsyncSession, org_id: uuid.UUID, keep_id: uuid.UUID, duplicate_id: uuid.UUID, user_id: uuid.UUID
) -> MergeResult:
    if keep_id == duplicate_id:
        raise AppError("Choose two different patient records.")
    # Lock both rows in id order (no deadlock when two merges touch the same pair).
    rows = (
        (
            await session.execute(
                select(Patient)
                .where(
                    Patient.organization_id == org_id,
                    Patient.id.in_((keep_id, duplicate_id)),
                    Patient.deleted_at.is_(None),
                )
                .order_by(Patient.id)
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    by_id = {p.id: p for p in rows}
    keep, dup = by_id.get(keep_id), by_id.get(duplicate_id)
    if keep is None or dup is None:
        raise NotFound("Patient not found")
    pending_deletion = (
        await session.execute(
            select(DataDeletionRequest.id).where(
                DataDeletionRequest.organization_id == org_id,
                DataDeletionRequest.patient_id.in_((keep_id, duplicate_id)),
                DataDeletionRequest.status == "requested",
            )
        )
    ).first()
    if pending_deletion:
        raise Conflict(
            "A data deletion request is open for one of these patients. Resolve it before merging."
        )

    moved: dict[str, int] = {}
    for table in _patient_tables():
        stmt = update(table).where(table.c.patient_id == duplicate_id).values(patient_id=keep_id)
        if "organization_id" in table.c:
            stmt = stmt.where(table.c.organization_id == org_id)
        count = (await session.execute(stmt)).rowcount  # type: ignore[attr-defined]
        if count:
            moved[table.name] = int(count)

    session.add(
        PatientIdentifier(
            organization_id=org_id,
            patient_id=keep_id,
            system=MERGED_MRN_SYSTEM,
            value_enc=encrypt_str(dup.mrn) or b"",
            value_hash=_merged_mrn_hash(dup.mrn),
        )
    )
    if dup.legal_hold and not keep.legal_hold:
        keep.legal_hold = True
        keep.legal_hold_reason = (dup.legal_hold_reason or "Held on merged record")[:300]
    dup.merged_into_patient_id = keep_id
    dup.deleted_at = utcnow()
    dup.updated_by = user_id
    keep.updated_by = user_id
    await session.flush()
    return MergeResult(kept=keep, moved=moved)


def _merged_mrn_hash(mrn: str) -> bytes:
    """Same blind index as any other identifier (patients.service._identifier_hash), so a search finds it."""
    return blind_index(mrn.lower(), purpose=f"patient_identifier:{MERGED_MRN_SYSTEM}") or b""


async def merged_target(session: AsyncSession, org_id: uuid.UUID, patient_id: uuid.UUID) -> uuid.UUID | None:
    """The kept record's id when ``patient_id`` was merged away, else None."""
    return (
        await session.execute(
            select(Patient.merged_into_patient_id).where(
                Patient.organization_id == org_id, Patient.id == patient_id
            )
        )
    ).scalar_one_or_none()
