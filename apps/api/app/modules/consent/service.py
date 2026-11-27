"""Consent capture and checks. Recording requires granted, unwithdrawn consent per purpose."""

from __future__ import annotations

import uuid
from typing import Literal

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import utcnow
from app.core.errors import AppError
from app.modules.consent.models import ConsentRecord

Purpose = Literal["audio_recording", "audio_retention", "ai_processing", "ehr_sharing"]


class ConsentRequired(AppError):
    status_code, code, title = 409, "consent_required", "Patient consent is required"


CONSENT_TEXT_VERSION = "translation-v1"

# Notice shown to the patient before recording, in their language. The Kannada and Hindi texts are
# DRAFTS: they must be reviewed by a qualified native speaker and legal adviser before production use.
CONSENT_NOTICES: dict[str, dict[str, str | bool]] = {
    "en": {
        "reviewed": True,
        "text": (
            "Your doctor would like to use a computer translation service so you can understand each other. "
            "Your voice will be sent to the service to be converted to text and translated. "
            "Recordings are not kept after translation. You can say no, or stop at any time."
        ),
    },
    "kn": {
        "reviewed": False,
        "text": (
            "ನೀವು ಮತ್ತು ನಿಮ್ಮ ವೈದ್ಯರು ಪರಸ್ಪರ ಅರ್ಥಮಾಡಿಕೊಳ್ಳಲು ವೈದ್ಯರು ಕಂಪ್ಯೂಟರ್ ಅನುವಾದ ಸೇವೆಯನ್ನು ಬಳಸಲು ಬಯಸುತ್ತಾರೆ. "
            "ನಿಮ್ಮ ಧ್ವನಿಯನ್ನು ಪಠ್ಯವಾಗಿ ಪರಿವರ್ತಿಸಿ ಅನುವಾದಿಸಲು ಸೇವೆಗೆ ಕಳುಹಿಸಲಾಗುತ್ತದೆ. "
            "ಅನುವಾದದ ನಂತರ ಧ್ವನಿಮುದ್ರಣಗಳನ್ನು ಇಟ್ಟುಕೊಳ್ಳುವುದಿಲ್ಲ. ನೀವು ಬೇಡವೆನ್ನಬಹುದು ಅಥವಾ ಯಾವಾಗ ಬೇಕಾದರೂ ನಿಲ್ಲಿಸಬಹುದು."
        ),
    },
    "hi": {
        "reviewed": False,
        "text": (
            "आपके डॉक्टर एक कंप्यूटर अनुवाद सेवा का उपयोग करना चाहते हैं ताकि आप एक-दूसरे को समझ सकें। "
            "आपकी आवाज़ को लिखित रूप में बदलने और अनुवाद करने के लिए सेवा को भेजा जाएगा। "
            "अनुवाद के बाद रिकॉर्डिंग नहीं रखी जाती। आप मना कर सकते हैं या कभी भी रोक सकते हैं।"
        ),
    },
}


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
    """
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
