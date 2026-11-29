"""Patient business logic: create/update with encryption, search, duplicates, timeline."""

from __future__ import annotations

import base64
import re
import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import Float, and_, func, literal, or_, select, text, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import (
    blind_index,
    decrypt_json,
    decrypt_str,
    encrypt_json,
    encrypt_str,
    normalize_email,
    normalize_name,
    normalize_phone,
)
from app.core.errors import AppError, PossibleDuplicate
from app.core.tenancy import TenantRepository
from app.modules.patients.models import (
    Patient,
    PatientAllergy,
    PatientCondition,
    PatientIdentifier,
    PatientMedication,
)
from app.modules.patients.schemas import (
    Address,
    DuplicateCandidate,
    DuplicateCheckRequest,
    DuplicateCheckResult,
    EmergencyContact,
    IdentifierIn,
    IdentifierOut,
    PatientCreate,
    PatientOut,
    PatientPage,
    PatientSummary,
    PatientUpdate,
    TimelineEvent,
)
from app.modules.translation.models import TranslationSession

DUPLICATE_THRESHOLD = 70
WARNING_THRESHOLD = 50
MAX_PAGE = 100


class PatientRepository(TenantRepository[Patient]):
    model = Patient


# --- helpers ------------------------------------------------------------------------------------


def full_name(p: Patient) -> str:
    return " ".join(x for x in (p.given_name, p.family_name) if x)


def age_years(p: Patient, today: date | None = None) -> tuple[int | None, bool]:
    today = today or date.today()
    if p.date_of_birth:
        dob = p.date_of_birth
        return today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day)), False
    if p.age_reported_years is not None:
        recorded = p.age_reported_at or today
        return p.age_reported_years + max(0, (today - recorded).days // 365), True
    return None, False


def _phone_hash(phone: str | None) -> bytes | None:
    return blind_index(normalize_phone(phone), purpose="patient_phone")


def _identifier_hash(system: str, value: str) -> bytes | None:
    return blind_index(re.sub(r"\s+", "", value).lower(), purpose=f"patient_identifier:{system}")


def _last4(p: Patient) -> str | None:
    phone = decrypt_str(p.phone_enc)
    return phone[-4:] if phone else None


async def _next_mrn(session: AsyncSession, org_id: uuid.UUID) -> str:
    value = (
        await session.execute(
            text(
                "INSERT INTO org_sequences (organization_id, name, last_value) VALUES (:org, 'mrn', 1) "
                "ON CONFLICT (organization_id, name) DO UPDATE SET last_value = org_sequences.last_value + 1 "
                "RETURNING last_value"
            ),
            {"org": org_id},
        )
    ).scalar_one()
    return f"P{int(value):06d}"


def _apply_fields(p: Patient, data: PatientCreate | PatientUpdate) -> None:
    p.given_name = data.given_name
    p.family_name = data.family_name
    p.full_name_search = normalize_name(" ".join(x for x in (data.given_name, data.family_name) if x))
    p.date_of_birth = data.date_of_birth
    if data.date_of_birth is None and data.age_years is not None:
        p.age_reported_years = data.age_years
        p.age_reported_at = date.today()
    elif data.date_of_birth is not None:
        p.age_reported_years = None
        p.age_reported_at = None
    p.gender = data.gender
    p.phone_enc = encrypt_str(data.phone)
    p.phone_hash = _phone_hash(data.phone)
    email = normalize_email(str(data.email)) if data.email else None
    p.email_enc = encrypt_str(email)
    p.email_hash = blind_index(email, purpose="patient_email")
    p.address_enc = encrypt_json(data.address.model_dump(exclude_none=True) if data.address else None)
    p.emergency_contact_enc = encrypt_json(
        data.emergency_contact.model_dump() if data.emergency_contact else None
    )
    p.preferred_language = data.preferred_language
    p.medical_history_summary = data.medical_history_summary


async def to_out(session: AsyncSession, p: Patient) -> PatientOut:
    idents = (
        (
            await session.execute(
                select(PatientIdentifier)
                .where(PatientIdentifier.patient_id == p.id)
                .order_by(PatientIdentifier.created_at)
            )
        )
        .scalars()
        .all()
    )
    years, estimated = age_years(p)
    address = decrypt_json(p.address_enc)
    contact = decrypt_json(p.emergency_contact_enc)
    return PatientOut(
        id=p.id,
        mrn=p.mrn,
        given_name=p.given_name,
        family_name=p.family_name,
        full_name=full_name(p),
        date_of_birth=p.date_of_birth,
        age_years=years,
        age_is_estimated=estimated,
        gender=p.gender,
        phone=decrypt_str(p.phone_enc),
        email=decrypt_str(p.email_enc),
        address=Address.model_validate(address) if address else None,
        preferred_language=p.preferred_language,
        emergency_contact=EmergencyContact.model_validate(contact) if contact else None,
        medical_history_summary=p.medical_history_summary,
        identifiers=[IdentifierOut(system=i.system, value=decrypt_str(i.value_enc) or "") for i in idents],
        created_at=p.created_at,
        updated_at=p.updated_at,
    )


def to_summary(p: Patient) -> PatientSummary:
    years, _ = age_years(p)
    return PatientSummary(
        id=p.id,
        mrn=p.mrn,
        full_name=full_name(p),
        age_years=years,
        gender=p.gender,
        phone_last4=_last4(p),
        preferred_language=p.preferred_language,
        created_at=p.created_at,
    )


# --- duplicates ---------------------------------------------------------------------------------


async def find_duplicates(
    session: AsyncSession, org_id: uuid.UUID, req: DuplicateCheckRequest
) -> DuplicateCheckResult:
    name = normalize_name(" ".join(x for x in (req.given_name, req.family_name) if x))
    phone_hash = _phone_hash(req.phone)
    ident_hashes = [h for h in (_identifier_hash(i.system, i.value) for i in req.identifiers) if h]

    similarity = func.similarity(Patient.full_name_search, name).cast(Float).label("sim")
    conditions: list[Any] = [similarity > 0.4]
    if phone_hash:
        conditions.append(Patient.phone_hash == phone_hash)
    if req.date_of_birth:
        conditions.append(Patient.date_of_birth == req.date_of_birth)
    ident_match = select(PatientIdentifier.patient_id).where(
        PatientIdentifier.organization_id == org_id, PatientIdentifier.value_hash.in_(ident_hashes)
    )
    if ident_hashes:
        conditions.append(Patient.id.in_(ident_match))

    stmt = (
        PatientRepository(session, org_id)
        .query()
        .add_columns(similarity)
        .where(or_(*conditions))
        .order_by(similarity.desc())
        .limit(25)
    )
    if req.exclude_patient_id:
        stmt = stmt.where(Patient.id != req.exclude_patient_id)
    rows = (await session.execute(stmt)).all()

    ident_patients: set[uuid.UUID] = set()
    if ident_hashes:
        ident_patients = set((await session.execute(ident_match)).scalars().all())

    candidates: list[DuplicateCandidate] = []
    for patient, sim in rows:
        score, reasons = 0, []
        if patient.id in ident_patients:
            score += 100
            reasons.append("same identifier")
        if phone_hash and patient.phone_hash == phone_hash:
            score += 40
            reasons.append("same phone number")
        if sim is not None and sim > 0.8:
            score += 40
            reasons.append("same name")
        elif sim is not None and sim > 0.6:
            score += 30
            reasons.append("similar name")
        if req.date_of_birth and patient.date_of_birth == req.date_of_birth:
            score += 30
            reasons.append("same date of birth")
        if req.gender != "unknown" and patient.gender == req.gender:
            score += 5
        if score >= WARNING_THRESHOLD:
            candidates.append(
                DuplicateCandidate(
                    id=patient.id,
                    mrn=patient.mrn,
                    full_name=full_name(patient),
                    date_of_birth=patient.date_of_birth,
                    gender=patient.gender,
                    phone_last4=_last4(patient),
                    score=min(score, 100),
                    reasons=reasons,
                )
            )
    candidates.sort(key=lambda c: c.score, reverse=True)
    return DuplicateCheckResult(
        is_likely_duplicate=any(c.score >= DUPLICATE_THRESHOLD for c in candidates),
        candidates=candidates[:10],
    )


# --- create / update ----------------------------------------------------------------------------


async def _add_identifiers(
    session: AsyncSession, org_id: uuid.UUID, patient_id: uuid.UUID, identifiers: list[IdentifierIn]
) -> None:
    for ident in identifiers:
        value_hash = _identifier_hash(ident.system, ident.value)
        clash = (
            await session.execute(
                select(PatientIdentifier.id).where(
                    PatientIdentifier.organization_id == org_id,
                    PatientIdentifier.system == ident.system,
                    PatientIdentifier.value_hash == value_hash,
                )
            )
        ).first()
        if clash:
            raise AppError(f"The {ident.system.replace('_', ' ')} is already linked to another patient.")
        session.add(
            PatientIdentifier(
                organization_id=org_id,
                patient_id=patient_id,
                system=ident.system,
                value_enc=encrypt_str(ident.value) or b"",
                value_hash=value_hash or b"",
            )
        )


async def create_patient(
    session: AsyncSession,
    org_id: uuid.UUID,
    user_id: uuid.UUID,
    data: PatientCreate,
    *,
    confirm_not_duplicate: bool,
) -> tuple[Patient, DuplicateCheckResult]:
    dup = await find_duplicates(
        session,
        org_id,
        DuplicateCheckRequest(
            given_name=data.given_name,
            family_name=data.family_name,
            date_of_birth=data.date_of_birth,
            gender=data.gender,
            phone=data.phone,
            identifiers=data.identifiers,
        ),
    )
    if dup.is_likely_duplicate and not confirm_not_duplicate:
        raise PossibleDuplicate(
            "A patient with similar details already exists. Open the existing record, or confirm this is a "
            "different person.",
            extra={"candidates": [c.model_dump(mode="json") for c in dup.candidates]},
        )
    patient = Patient(
        organization_id=org_id,
        mrn=await _next_mrn(session, org_id),
        created_by=user_id,
        updated_by=user_id,
        source="local",
    )
    _apply_fields(patient, data)
    PatientRepository(session, org_id).add(patient)
    await session.flush()
    await _add_identifiers(session, org_id, patient.id, data.identifiers)
    await session.flush()
    return patient, dup


async def update_patient(
    session: AsyncSession, patient: Patient, user_id: uuid.UUID, data: PatientUpdate
) -> list[str]:
    """Full replacement of the demographic fields. Returns the field names sent (for the audit log)."""
    _apply_fields(patient, data)
    patient.updated_by = user_id
    await session.flush()
    return sorted(data.model_fields_set)


# --- search & pagination ------------------------------------------------------------------------


def _encode_cursor(created_at: datetime, pid: uuid.UUID) -> str:
    return base64.urlsafe_b64encode(f"{created_at.isoformat()}|{pid}".encode()).decode()


def _decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        raw = base64.urlsafe_b64decode(cursor.encode()).decode()
        ts, pid = raw.split("|")
        return datetime.fromisoformat(ts), uuid.UUID(pid)
    except (ValueError, UnicodeDecodeError) as exc:
        raise AppError("Invalid cursor") from exc


def classify_query(q: str) -> str:
    stripped = q.strip()
    if re.fullmatch(r"[Pp]\d{1,9}", stripped):
        return "mrn"
    if len(re.sub(r"\D", "", stripped)) >= 6 and re.fullmatch(r"[+\d ()\-]+", stripped):
        return "phone"
    return "name"


async def search_patients(
    session: AsyncSession, org_id: uuid.UUID, q: str | None, dob: date | None, limit: int, cursor: str | None
) -> tuple[PatientPage, str]:
    limit = max(1, min(limit, MAX_PAGE))
    stmt = PatientRepository(session, org_id).query()
    if dob:
        stmt = stmt.where(Patient.date_of_birth == dob)
    kind = "list"
    if q and q.strip():
        kind = classify_query(q)
        if kind == "mrn":
            stmt = stmt.where(Patient.mrn == q.strip().upper())
        elif kind == "phone":
            stmt = stmt.where(Patient.phone_hash == _phone_hash(q))
        else:
            term = normalize_name(q)
            sim = func.similarity(Patient.full_name_search, term)
            stmt = stmt.where(
                or_(
                    Patient.full_name_search.op("%")(term),
                    Patient.full_name_search.contains(term, autoescape=True),
                )
            )
            stmt = stmt.order_by(sim.desc(), Patient.created_at.desc()).limit(min(limit, 50))
            rows = (await session.execute(stmt)).scalars().all()
            return PatientPage(items=[to_summary(p) for p in rows], next_cursor=None), kind

    if cursor:
        c_at, c_id = _decode_cursor(cursor)
        stmt = stmt.where(or_(Patient.created_at < c_at, and_(Patient.created_at == c_at, Patient.id < c_id)))
    stmt = stmt.order_by(Patient.created_at.desc(), Patient.id.desc()).limit(limit + 1)
    rows = list((await session.execute(stmt)).scalars().all())
    next_cursor = (
        _encode_cursor(rows[limit - 1].created_at, rows[limit - 1].id) if len(rows) > limit else None
    )
    return PatientPage(items=[to_summary(p) for p in rows[:limit]], next_cursor=next_cursor), kind


# --- timeline -----------------------------------------------------------------------------------


async def timeline(session: AsyncSession, org_id: uuid.UUID, patient: Patient) -> list[TimelineEvent]:
    def part(model: Any, kind: str, title_col: Any) -> Any:
        return select(
            model.created_at.label("at"),
            literal(kind).label("type"),
            title_col.label("title"),
            literal(model.__tablename__).label("resource_type"),
            model.id.label("resource_id"),
        ).where(model.organization_id == org_id, model.patient_id == patient.id, model.deleted_at.is_(None))

    stmt = (
        union_all(
            part(PatientAllergy, "allergy_recorded", PatientAllergy.substance_text),
            part(PatientCondition, "condition_recorded", PatientCondition.display_text),
            part(PatientMedication, "medication_recorded", PatientMedication.name_text),
        )
        .order_by(text("at DESC"))
        .limit(200)
    )
    events = [
        TimelineEvent(
            at=r.at, type=r.type, title=r.title, resource_type=r.resource_type, resource_id=r.resource_id
        )
        for r in (await session.execute(stmt)).all()
    ]
    conversations = await session.execute(
        select(TranslationSession.id, TranslationSession.started_at, TranslationSession.turn_count).where(
            TranslationSession.organization_id == org_id,
            TranslationSession.patient_id == patient.id,
            TranslationSession.consultation_id.is_(None),
        )
    )
    events.extend(
        TimelineEvent(
            at=c.started_at,
            type="conversation",
            title=f"Translated conversation ({c.turn_count} turns)",
            resource_type="translation_sessions",
            resource_id=c.id,
        )
        for c in conversations.all()
    )
    events.append(
        TimelineEvent(
            at=patient.created_at,
            type="patient_registered",
            title="Patient registered",
            resource_type="patients",
            resource_id=patient.id,
        )
    )
    events.sort(key=lambda e: e.at, reverse=True)
    return events
