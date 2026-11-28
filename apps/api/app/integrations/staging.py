"""Inbound staging (ADR-0007): external data waits in ``external_records`` until a user links or imports it.

Nothing here merges automatically. Linking a patient needs an explicit choice (existing patient, or a new one
after the Phase 1 duplicate check); each staged fact is imported only if the user selects it.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import decrypt_json, encrypt_json, encrypt_str
from app.core.db import utcnow
from app.core.errors import AppError, Conflict, NotFound
from app.integrations.canonical import (
    CanonicalAllergy,
    CanonicalCondition,
    CanonicalEncounter,
    CanonicalMedicationStatement,
    CanonicalObservation,
    CanonicalPatient,
    CanonicalPatientBundle,
    PatientQuery,
    ResourceKind,
)
from app.integrations.canonical.converters import ehr_system
from app.integrations.connectors.base import ConnectorError, connector_for
from app.integrations.contexts import context
from app.integrations.models import EhrConnection, ExternalRecord
from app.integrations.schemas import EhrPatientOut, LinkOut, LinkRequest, LocalMatch, StagedRecordOut
from app.modules.patients import service as patients
from app.modules.patients.models import (
    Patient,
    PatientAllergy,
    PatientCondition,
    PatientIdentifier,
    PatientMedication,
)
from app.modules.patients.schemas import DuplicateCheckRequest, PatientCreate

RECORD_LABELS = {
    "patient": "Patient",
    "allergy": "Allergy",
    "condition": "Condition",
    "medication": "Medication",
    "observation": "Observation",
    "encounter": "Encounter",
}
_MODELS: dict[str, type[Any]] = {
    "patient": CanonicalPatient,
    "allergy": CanonicalAllergy,
    "condition": CanonicalCondition,
    "medication": CanonicalMedicationStatement,
    "observation": CanonicalObservation,
    "encounter": CanonicalEncounter,
}


def _ident_hash(connection_id: uuid.UUID, external_id: str) -> bytes:
    h = patients._identifier_hash(
        ehr_system(connection_id), external_id
    )  # same hashing as Phase 1 identifiers
    assert h is not None
    return h


async def linked_patient_id(
    session: AsyncSession, org_id: uuid.UUID, connection_id: uuid.UUID, external_id: str
) -> uuid.UUID | None:
    return (
        await session.execute(
            select(PatientIdentifier.patient_id).where(
                PatientIdentifier.organization_id == org_id,
                PatientIdentifier.system == ehr_system(connection_id),
                PatientIdentifier.value_hash == _ident_hash(connection_id, external_id),
            )
        )
    ).scalar_one_or_none()


async def local_matches(session: AsyncSession, org_id: uuid.UUID, p: CanonicalPatient) -> list[LocalMatch]:
    dup = await patients.find_duplicates(
        session,
        org_id,
        DuplicateCheckRequest(
            given_name=p.given_name, family_name=p.family_name, date_of_birth=p.birth_date, gender=p.gender
        ),
    )
    return [
        LocalMatch(patient_id=c.id, mrn=c.mrn, full_name=c.full_name, score=c.score, reasons=c.reasons)
        for c in dup.candidates
    ]


async def search_ehr(session: AsyncSession, conn: EhrConnection, query: PatientQuery) -> list[EhrPatientOut]:
    if conn.status != "active":
        raise Conflict("The connection is not active. Test it first.")
    try:
        found = await connector_for(conn.connector_type, await context(session, conn)).search_patients(query)
    except ConnectorError as exc:
        raise AppError(exc.message, extra={"kind": exc.kind}) from None
    out = []
    for p in found:
        linked = (
            await linked_patient_id(session, conn.organization_id, conn.id, p.external_id)
            if p.external_id
            else None
        )
        out.append(
            EhrPatientOut(
                external_id=p.external_id,
                given_name=p.given_name,
                family_name=p.family_name,
                birth_date=p.birth_date,
                gender=p.gender,
                identifiers=[i.model_dump() for i in p.identifiers],
                linked_patient_id=linked,
                local_matches=[] if linked else await local_matches(session, conn.organization_id, p),
            )
        )
    return out


def _payload_hash(resource_type: str, payload: dict[str, Any]) -> str:
    canonical = json.dumps(
        {"t": resource_type, "p": payload}, sort_keys=True, separators=(",", ":"), default=str
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


async def stage_record(
    session: AsyncSession,
    conn: EhrConnection,
    resource_type: str,
    external_id: str,
    resource: dict[str, Any],
    patient_external_id: str | None,
) -> ExternalRecord:
    """Insert once per (connection, type, external id, content). A replay returns the existing row."""
    payload = {"patient_external_id": patient_external_id, "resource": resource}
    sha = _payload_hash(resource_type, payload)
    stmt = (
        insert(ExternalRecord)
        .values(
            id=uuid.uuid4(),
            organization_id=conn.organization_id,
            connection_id=conn.id,
            resource_type=resource_type,
            external_id=external_id[:300],
            payload_enc=encrypt_json(payload),
            payload_sha256=sha,
            summary=f"{RECORD_LABELS.get(resource_type, resource_type)} from {conn.name}"[:200],
            fetched_at=utcnow(),
            status="staged",
        )
        .on_conflict_do_nothing(constraint="uq_external_records_version")
        .returning(ExternalRecord.id)
    )
    new_id = (await session.execute(stmt)).scalar_one_or_none()
    rid = (
        new_id
        or (
            await session.execute(
                select(ExternalRecord.id).where(
                    ExternalRecord.organization_id == conn.organization_id,
                    ExternalRecord.connection_id == conn.id,
                    ExternalRecord.resource_type == resource_type,
                    ExternalRecord.external_id == external_id[:300],
                    ExternalRecord.payload_sha256 == sha,
                )
            )
        ).scalar_one()
    )
    rec = await session.get(ExternalRecord, rid)
    assert rec is not None
    return rec


async def stage_bundle(
    session: AsyncSession, conn: EhrConnection, bundle: CanonicalPatientBundle
) -> tuple[ExternalRecord, list[ExternalRecord]]:
    ext = bundle.patient.external_id
    if not ext:
        raise AppError("The EHR patient has no id.")
    patient_rec = await stage_record(
        session, conn, "patient", ext, bundle.patient.model_dump(mode="json"), ext
    )
    records: list[ExternalRecord] = []
    groups: list[tuple[str, list[Any]]] = [
        ("allergy", bundle.allergies),
        ("condition", bundle.conditions),
        ("medication", bundle.medications),
        ("observation", bundle.observations),
        ("encounter", bundle.encounters),
    ]
    for rtype, items in groups:
        for n, item in enumerate(items):
            rid = item.external_id or f"{ext}:{rtype}:{n}"
            records.append(await stage_record(session, conn, rtype, rid, item.model_dump(mode="json"), ext))
    linked = await linked_patient_id(session, conn.organization_id, conn.id, ext)
    if linked:
        patient_rec.patient_id = linked
    return patient_rec, records


async def stage_from_ehr(
    session: AsyncSession, conn: EhrConnection, external_patient_id: str, include: set[ResourceKind]
) -> tuple[ExternalRecord, list[ExternalRecord], int]:
    if conn.status != "active":
        raise Conflict("The connection is not active. Test it first.")
    try:
        bundle = await connector_for(conn.connector_type, await context(session, conn)).fetch_patient_bundle(
            external_patient_id, include
        )
    except ConnectorError as exc:
        raise AppError(exc.message, extra={"kind": exc.kind}) from None
    patient_rec, records = await stage_bundle(session, conn, bundle)
    return patient_rec, records, bundle.rejected


def record_out(rec: ExternalRecord, conn_name: str) -> StagedRecordOut:
    payload = decrypt_json(rec.payload_enc) or {}
    return StagedRecordOut(
        id=rec.id,
        connection_id=rec.connection_id,
        connection_name=conn_name,
        resource_type=rec.resource_type,
        external_id=rec.external_id,
        summary=rec.summary,
        status=rec.status,
        patient_id=rec.patient_id,
        payload=payload.get("resource", {}),
        fetched_at=rec.fetched_at,
        reviewed_at=rec.reviewed_at,
    )


async def list_records(
    session: AsyncSession,
    org_id: uuid.UUID,
    *,
    status: str | None = "staged",
    patient_external_id: str | None = None,
    connection_id: uuid.UUID | None = None,
    limit: int = 200,
) -> list[StagedRecordOut]:
    stmt = (
        select(ExternalRecord, EhrConnection.name)
        .join(EhrConnection, EhrConnection.id == ExternalRecord.connection_id)
        .where(ExternalRecord.organization_id == org_id)
        .order_by(ExternalRecord.fetched_at.desc())
        .limit(limit)
    )
    if status:
        stmt = stmt.where(ExternalRecord.status == status)
    if connection_id:
        stmt = stmt.where(ExternalRecord.connection_id == connection_id)
    rows: list[tuple[ExternalRecord, str]] = [(r, n) for r, n in (await session.execute(stmt)).all()]
    if patient_external_id:
        rows = [
            (r, name)
            for r, name in rows
            if (decrypt_json(r.payload_enc) or {}).get("patient_external_id") == patient_external_id
        ]
    return [record_out(r, name) for r, name in rows]


async def _get_record(session: AsyncSession, org_id: uuid.UUID, record_id: uuid.UUID) -> ExternalRecord:
    rec = (
        await session.execute(
            select(ExternalRecord).where(
                ExternalRecord.organization_id == org_id, ExternalRecord.id == record_id
            )
        )
    ).scalar_one_or_none()
    if rec is None:
        raise NotFound("Staged record not found")
    return rec


async def records_for_patient(
    session: AsyncSession, org_id: uuid.UUID, patient_record_id: uuid.UUID
) -> tuple[ExternalRecord, list[ExternalRecord]]:
    """The staged patient and the staged facts fetched with it (same connection and external patient)."""
    prec = await _get_record(session, org_id, patient_record_id)
    if prec.resource_type != "patient":
        raise AppError("Choose a staged patient record.")
    rows = (
        await session.execute(
            select(ExternalRecord)
            .where(
                ExternalRecord.organization_id == org_id,
                ExternalRecord.connection_id == prec.connection_id,
                ExternalRecord.resource_type != "patient",
            )
            .order_by(ExternalRecord.fetched_at)
        )
    ).scalars()
    facts = [
        r for r in rows if (decrypt_json(r.payload_enc) or {}).get("patient_external_id") == prec.external_id
    ]
    return prec, facts


def _norm(text: str) -> str:
    return " ".join(text.lower().split())


async def _existing_names(
    session: AsyncSession, model: Any, column: Any, org_id: uuid.UUID, patient_id: uuid.UUID
) -> set[str]:
    rows = (
        await session.execute(
            select(column).where(
                model.organization_id == org_id, model.patient_id == patient_id, model.deleted_at.is_(None)
            )
        )
    ).scalars()
    return {_norm(v) for v in rows if v}


async def link(
    session: AsyncSession,
    org_id: uuid.UUID,
    user_id: uuid.UUID,
    patient_record_id: uuid.UUID,
    req: LinkRequest,
) -> LinkOut:
    prec, facts = await records_for_patient(session, org_id, patient_record_id)
    if prec.status == "rejected":
        raise Conflict("This staged patient was rejected.")
    conn = await session.get(EhrConnection, prec.connection_id)
    assert conn is not None
    payload = (decrypt_json(prec.payload_enc) or {}).get("resource", {})
    try:
        canonical = CanonicalPatient.model_validate(payload)
    except ValidationError:
        raise AppError("The staged patient failed validation and cannot be imported.") from None

    already = await linked_patient_id(session, org_id, conn.id, prec.external_id)
    if req.action == "link":
        if req.patient_id is None:
            raise AppError("Choose the existing patient to link.")
        patient = (
            await session.execute(
                select(Patient).where(
                    Patient.organization_id == org_id,
                    Patient.id == req.patient_id,
                    Patient.deleted_at.is_(None),
                )
            )
        ).scalar_one_or_none()
        if patient is None:
            raise NotFound("Patient not found")
        if already and already != patient.id:
            raise Conflict("This EHR patient is already linked to another local patient.")
    else:
        if already:
            raise Conflict("This EHR patient is already linked. Link to that patient instead.")
        patient, _ = await patients.create_patient(
            session,
            org_id,
            user_id,
            PatientCreate(
                given_name=canonical.given_name,
                family_name=canonical.family_name,
                date_of_birth=canonical.birth_date,
                gender=canonical.gender,
            ),
            confirm_not_duplicate=req.confirm_not_duplicate,
        )
        patient.source = "ehr"
    if not already:
        other = (
            await session.execute(
                select(PatientIdentifier.id).where(
                    PatientIdentifier.organization_id == org_id,
                    PatientIdentifier.patient_id == patient.id,
                    PatientIdentifier.system == ehr_system(conn.id),
                )
            )
        ).first()
        if other:
            raise Conflict("This local patient is already linked to a different patient in that EHR.")
        session.add(
            PatientIdentifier(
                organization_id=org_id,
                patient_id=patient.id,
                system=ehr_system(conn.id),
                value_enc=encrypt_str(prec.external_id) or b"",
                value_hash=_ident_hash(conn.id, prec.external_id),
            )
        )
    now = utcnow()
    prec.status, prec.patient_id, prec.reviewed_by, prec.reviewed_at = "linked", patient.id, user_id, now

    wanted = set(req.import_record_ids)
    unknown = wanted - {f.id for f in facts}
    if unknown:
        raise AppError("Some selected records do not belong to this staged patient.")
    imported = present = 0
    allergy_names = await _existing_names(
        session, PatientAllergy, PatientAllergy.substance_text, org_id, patient.id
    )
    condition_names = await _existing_names(
        session, PatientCondition, PatientCondition.display_text, org_id, patient.id
    )
    med_names = await _existing_names(
        session, PatientMedication, PatientMedication.name_text, org_id, patient.id
    )
    for rec in facts:
        if rec.id not in wanted or rec.status != "staged":
            continue
        resource = (decrypt_json(rec.payload_enc) or {}).get("resource", {})
        common = {
            "organization_id": org_id,
            "patient_id": patient.id,
            "source": "ehr",
            "source_document_type": "external_record",
            "source_document_id": rec.id,
            "recorded_by": user_id,
        }
        try:
            if rec.resource_type == "allergy":
                a = CanonicalAllergy.model_validate(resource)
                if _norm(a.substance) in allergy_names:
                    present += 1
                else:
                    session.add(
                        PatientAllergy(
                            **common,
                            substance_text=a.substance,
                            substance_code=a.code,
                            code_system=(a.code_system or None) and a.code_system[:40],
                            reaction=a.reaction,
                            severity=a.severity,
                            clinical_status=a.clinical_status,
                            verification_status=a.verification_status.replace("-", "_"),
                        )
                    )
                    allergy_names.add(_norm(a.substance))
                    imported += 1
            elif rec.resource_type == "condition":
                c = CanonicalCondition.model_validate(resource)
                if _norm(c.display) in condition_names:
                    present += 1
                else:
                    session.add(
                        PatientCondition(
                            **common,
                            display_text=c.display,
                            code=c.code,
                            code_system=(c.code_system or None) and c.code_system[:40],
                            clinical_status=c.clinical_status,
                            verification_status="unconfirmed",
                            onset_date=c.onset_date,
                        )
                    )
                    condition_names.add(_norm(c.display))
                    imported += 1
            elif rec.resource_type == "medication":
                m = CanonicalMedicationStatement.model_validate(resource)
                if _norm(m.name) in med_names:
                    present += 1
                else:
                    status = {"on-hold": "stopped"}.get(m.status, m.status)
                    session.add(
                        PatientMedication(
                            **common,
                            name_text=m.name,
                            dose_text=m.dose,
                            route=m.route,
                            frequency_text=m.frequency,
                            status=status
                            if status in ("active", "stopped", "completed", "unknown")
                            else "unknown",
                        )
                    )
                    med_names.add(_norm(m.name))
                    imported += 1
            else:
                label = RECORD_LABELS.get(rec.resource_type, rec.resource_type)
                raise AppError(f"{label} records are shown for reference and cannot be imported yet.")
        except ValidationError:
            raise AppError("A selected record failed validation and cannot be imported.") from None
        rec.status, rec.patient_id, rec.reviewed_by, rec.reviewed_at = "linked", patient.id, user_id, now
    for rec in facts:
        if rec.patient_id is None:
            rec.patient_id = patient.id  # shown on the patient as "from EHR, not imported"
    await session.flush()
    return LinkOut(patient_id=patient.id, imported=imported, already_present=present)


async def reject(
    session: AsyncSession, org_id: uuid.UUID, user_id: uuid.UUID, record_ids: list[uuid.UUID]
) -> int:
    n = 0
    for rid in record_ids:
        rec = await _get_record(session, org_id, rid)
        if rec.status == "staged":
            rec.status, rec.reviewed_by, rec.reviewed_at = "rejected", user_id, utcnow()
            n += 1
    await session.flush()
    return n


async def staged_count(session: AsyncSession, org_id: uuid.UUID) -> int:
    return int(
        (
            await session.execute(
                select(func.count())
                .select_from(ExternalRecord)
                .where(
                    ExternalRecord.organization_id == org_id,
                    ExternalRecord.status == "staged",
                    ExternalRecord.resource_type == "patient",
                )
            )
        ).scalar_one()
    )


def validate_inbound(resource_type: str, data: dict[str, Any]) -> dict[str, Any]:
    model = _MODELS.get(resource_type)
    if model is None:
        raise AppError(f"Unsupported resource type {resource_type!r}.")
    try:
        return dict(model.model_validate(data).model_dump(mode="json"))
    except ValidationError as exc:
        fields = sorted({".".join(str(p) for p in e["loc"]) for e in exc.errors()})
        raise AppError(f"The {resource_type} payload is invalid: {', '.join(fields)[:200]}") from None
