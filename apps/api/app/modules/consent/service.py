"""Consent capture and checks. Recording requires granted, unwithdrawn consent per purpose."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Literal

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.db import utcnow
from app.core.errors import AppError
from app.modules.consent.models import ConsentRecord

Purpose = Literal["audio_recording", "audio_retention", "ai_processing", "ehr_sharing"]


class ConsentRequired(AppError):
    status_code, code, title = 409, "consent_required", "Patient consent is required"


_NOTICES = json.loads(Path(__file__).with_name("notices.json").read_text(encoding="utf-8"))
CONSENT_TEXT_VERSION: str = _NOTICES["version"]

# Notice shown to the patient before recording, in their language (see notices.json for review status).
CONSENT_NOTICES: dict[str, dict[str, str | bool]] = _NOTICES["notices"]


async def record(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
    captured_by: uuid.UUID,
    purposes: list[Purpose],
    granted: bool,
    method: str,
    language_presented: str,
    translation_session_id: uuid.UUID | None = None,
    patient_id: uuid.UUID | None = None,
    consultation_id: uuid.UUID | None = None,
    witness_name: str | None = None,
) -> list[ConsentRecord]:
    if translation_session_id is None and patient_id is None and consultation_id is None:
        raise AppError("Consent must refer to a patient, a consultation or a translation session.")
    now = utcnow()
    rows = []
    for purpose in purposes:
        row = ConsentRecord(
            organization_id=organization_id,
            patient_id=patient_id,
            translation_session_id=translation_session_id,
            consultation_id=consultation_id,
            purpose=purpose,
            status="granted" if granted else "denied",
            method=method,
            consent_text_version=CONSENT_TEXT_VERSION,
            language_presented=language_presented,
            captured_by=captured_by,
            witness_name=witness_name,
            granted_at=now if granted else None,
        )
        session.add(row)
        rows.append(row)
    await session.flush()
    return rows


async def withdraw(session: AsyncSession, organization_id: uuid.UUID, consent_id: uuid.UUID) -> ConsentRecord:
    row = (
        await session.execute(
            select(ConsentRecord)
            .where(ConsentRecord.organization_id == organization_id, ConsentRecord.id == consent_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if row is None:
        raise AppError("Consent record not found.")
    row.status = "withdrawn"
    row.withdrawn_at = utcnow()
    return row


async def missing_purposes(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
    purposes: list[Purpose],
    translation_session_id: uuid.UUID | None = None,
    consultation_id: uuid.UUID | None = None,
) -> list[str]:
    """Purposes without a current grant for THIS session/consultation (the latest record per purpose decides).

    Consent is scoped to the encounter it was given for: an earlier session's consent for the same
    patient never carries over.

    DEMO_SKIP_CONSENT (demonstrations with synthetic patients; refused in production): nothing is missing.
    """
    if get_settings().demo_skip_consent:
        return []
    subject = []
    if translation_session_id:
        subject.append(ConsentRecord.translation_session_id == translation_session_id)
    if consultation_id:
        subject.append(ConsentRecord.consultation_id == consultation_id)
    if not subject:
        return list(purposes)

    rows = (
        await session.execute(
            select(ConsentRecord.purpose, ConsentRecord.status, ConsentRecord.expires_at)
            .where(
                ConsentRecord.organization_id == organization_id,
                or_(*subject),
                ConsentRecord.purpose.in_(purposes),
            )
            .order_by(ConsentRecord.created_at.desc())
        )
    ).all()
    latest: dict[str, tuple[str, object]] = {}
    for purpose, status, expires_at in rows:
        latest.setdefault(purpose, (status, expires_at))
    now = utcnow()
    return [
        p
        for p in purposes
        if p not in latest or latest[p][0] != "granted" or (latest[p][1] is not None and latest[p][1] <= now)  # type: ignore[operator]
    ]
