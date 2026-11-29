"""Prescription drafting, review and signing. Business rules live here; routers stay thin.

The AI only extracts the doctor's words. Drafts stay drafts until the doctor answers every clarification,
verifies every item, acknowledges every hard warning and signs; the database enforces the same gate.
"""

from __future__ import annotations

import re
import uuid
from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai import service as ai
from app.ai.interfaces import ASRHints, AudioInput, Capability, LLMInputs
from app.ai.safety.terms import find_terms
from app.ai.service import AICallContext
from app.core.db import utcnow
from app.core.errors import AppError, Conflict, NotFound
from app.core.timefmt import local, org_zone
from app.modules.consultations.models import Consultation
from app.modules.documents import lifecycle
from app.modules.documents.service import store_generated_pdf
from app.modules.organizations.branding import letterhead
from app.modules.organizations.models import Organization
from app.modules.patients.models import Patient, PatientMedication
from app.modules.patients.service import age_years, full_name
from app.modules.prescriptions import drafting, parsing, prompt
from app.modules.prescriptions.knowledge import get_knowledge_provider
from app.modules.prescriptions.models import Prescription, PrescriptionTemplate
from app.modules.prescriptions.schemas import (
    EDITABLE_FIELDS,
    Dictation,
    ItemEdit,
    RxContent,
    RxItem,
    RxParse,
    RxSummary,
    RxUpdate,
)
from app.modules.prescriptions.validation import active_allergies, validate_item
from app.modules.translation.models import Transcript
from app.modules.users.models import Doctor, User
from app.pdf.render import RxLineView, RxView, render_prescription
from app.storage.objects import get_decrypted

DOC_TYPE: lifecycle.DocType = "prescription"


class ApprovalBlocked(AppError):
    status_code, code, title = 409, "approval_blocked", "The prescription cannot be signed yet"


# --- reading ---------------------------------------------------------------------------------------------


async def get(
    session: AsyncSession, org_id: uuid.UUID, rx_id: uuid.UUID, *, lock: bool = False
) -> Prescription:
    stmt = select(Prescription).where(Prescription.organization_id == org_id, Prescription.id == rx_id)
    if lock:
        stmt = stmt.with_for_update()
    rx = (await session.execute(stmt)).scalar_one_or_none()
    if rx is None:
        raise NotFound("Prescription not found")
    return rx


def content_of(rx: Prescription) -> RxContent:
    return RxContent.model_validate(rx.content)


def summary(rx: Prescription, doctor_blockers: list[str] | None = None) -> RxSummary:
    c = content_of(rx)
    open_c = sum(len(i.open_clarifications) for i in c.items)
    unverified = sum(i.item_status != "verified" for i in c.items)
    unacked = sum(1 for i in c.items for w in i.warnings if w.severity == "hard" and not w.acknowledged)
    blockers: list[str] = []
    if not c.items:
        blockers.append("Add at least one medicine.")
    if open_c:
        blockers.append(f"{open_c} question(s) to answer.")
    if unverified:
        blockers.append(f"{unverified} item(s) not verified.")
    if unacked:
        blockers.append(f"{unacked} safety warning(s) not acknowledged.")
    blockers += doctor_blockers or []
    return RxSummary(
        items=len(c.items),
        open_clarifications=open_c,
        unverified_items=unverified,
        unacknowledged_hard_warnings=unacked,
        blockers=blockers if rx.status == "draft" else [],
        can_approve=rx.status == "draft" and not blockers,
    )


async def doctor_blockers(session: AsyncSession, user_id: uuid.UUID) -> list[str]:
    doctor = (await session.execute(select(Doctor).where(Doctor.user_id == user_id))).scalar_one_or_none()
    blockers = []
    if doctor is None or not doctor.registration_number:
        blockers.append("Add your medical registration number to your profile.")
    if doctor is None or not doctor.signature_storage_key:
        blockers.append("Upload your signature in your profile.")
    return blockers


# --- creating and drafting -------------------------------------------------------------------------------


async def create(
    session: AsyncSession,
    org_id: uuid.UUID,
    user_id: uuid.UUID,
    patient_id: uuid.UUID,
    consultation_id: uuid.UUID | None,
    encounter_id: uuid.UUID | None,
) -> Prescription:
    patient = (
        await session.execute(
            select(Patient).where(Patient.organization_id == org_id, Patient.id == patient_id)
        )
    ).scalar_one_or_none()
    if patient is None:
        raise NotFound("Patient not found")
    if consultation_id is not None:
        c = (
            await session.execute(
                select(Consultation).where(
                    Consultation.organization_id == org_id, Consultation.id == consultation_id
                )
            )
        ).scalar_one_or_none()
        if c is None or c.patient_id != patient_id:
            raise NotFound("Consultation not found for this patient")
    rx = Prescription(
        organization_id=org_id,
        patient_id=patient_id,
        author_user_id=user_id,
        consultation_id=consultation_id,
        encounter_id=encounter_id,
        status="draft",
        content=RxContent().model_dump(mode="json"),
    )
    session.add(rx)
    await session.flush()
    await lifecycle.snapshot(session, rx, DOC_TYPE, "human_edit", user_id, "Created")
    return rx


async def transcribe(
    session: AsyncSession, rx: Prescription, user_id: uuid.UUID, audio: AudioInput, language: str
) -> tuple[str, dict[str, Any]]:
    ctx = AICallContext(
        organization_id=rx.organization_id,
        user_id=user_id,
        session=session,
        task="rx_dictation_asr",
        language=language,
        resource_type="prescription",
        resource_id=rx.id,
    )
    result = await ai.call(
        Capability.ASR, lambda p: p.transcribe(audio, language, ASRHints()), ctx=ctx, key=language
    )
    if not result.text.strip():
        raise AppError("No speech was recognised. Please dictate again, closer to the microphone.")
    meta = {
        "provider": result.meta.provider,
        "model": result.meta.model,
        "is_mock": result.meta.is_mock,
        "confidence": result.confidence,
    }
    return result.text.strip(), meta


async def add_dictation(
    session: AsyncSession,
    rx: Prescription,
    user_id: uuid.UUID,
    text: str,
    language: str,
    input_mode: str,
    asr_meta: dict[str, Any] | None = None,
) -> Prescription:
    lifecycle.ensure_draft(rx)
    content = content_of(rx)
    dictation = Dictation(
        id=drafting.new_id("d"),
        text=text.strip(),
        language=language,
        input_mode=input_mode,
        asr_provider=(asr_meta or {}).get("provider"),
        asr_model=(asr_meta or {}).get("model"),
        asr_confidence=(asr_meta or {}).get("confidence"),
        is_mock=bool((asr_meta or {}).get("is_mock")),
        created_at=utcnow(),
    )
    inputs = LLMInputs(
        instructions=prompt.SYSTEM_PROMPT,
        data=prompt.build_data(dictation.text, language),
        max_output_tokens=4000,
        mock_output=drafting.dev_mock_parse(dictation.text),
    )
    ctx = AICallContext(
        organization_id=rx.organization_id,
        user_id=user_id,
        session=session,
        task="rx_parse",
        language=language,
        resource_type="prescription",
        resource_id=rx.id,
    )
    result = await ai.call(
        Capability.LLM, lambda p: p.generate_structured("rx_parse", RxParse, inputs), ctx=ctx
    )
    parsed: RxParse = result.output
    items, stats = await drafting.items_from_parse(
        session, rx.organization_id, parsed, dictation, start_position=len(content.items)
    )
    content.dictations.append(dictation)
    content.items.extend(items)
    for field in ("diagnosis_text", "general_instructions", "follow_up_text"):
        value = getattr(parsed, field)
        if value and not getattr(content, field) and drafting.grounded(value, dictation.text):
            setattr(content, field, value.strip())
    await _validate_all(session, rx, content)
    rx.content = content.model_dump(mode="json")
    rx.ai_meta = {
        "provider": result.meta.provider,
        "model": result.meta.model,
        "is_mock": result.meta.is_mock or dictation.is_mock,
        "prompt_version": prompt.PROMPT_VERSION,
        "last_parse": stats.as_dict(),
    }
    await lifecycle.snapshot(
        session, rx, DOC_TYPE, "ai_generated", user_id, f"Dictation parsed: {len(items)} item(s)"
    )
    return rx


async def _validate_all(session: AsyncSession, rx: Prescription, content: RxContent) -> None:
    patient = (await session.execute(select(Patient).where(Patient.id == rx.patient_id))).scalar_one()
    allergies = await active_allergies(session, rx.organization_id, rx.patient_id)
    age, _ = age_years(patient)
    for item in content.items:
        await validate_item(session, rx.organization_id, item, allergies, age)
    generics = sorted({i.generic_name for i in content.items if i.generic_name})
    content.interaction_check = await get_knowledge_provider().check_interactions(generics)


# --- editing ---------------------------------------------------------------------------------------------


def _find(content: RxContent, item_id: str) -> RxItem:
    for item in content.items:
        if item.id == item_id:
            return item
    raise NotFound("Item not found")


async def _apply_edit(session: AsyncSession, org_id: uuid.UUID, content: RxContent, edit: ItemEdit) -> None:
    if edit.id is None:
        if not edit.medicine_name_text:
            raise AppError("A new item needs a medicine name.")
        item = RxItem(
            id=drafting.new_id("it"),
            position=len(content.items),
            medicine_name_text=edit.medicine_name_text,
            provenance="doctor_entered",
        )
        content.items.append(item)
    else:
        item = _find(content, edit.id)
        if edit.delete:
            content.items.remove(item)
            for i, other in enumerate(content.items):
                other.position = i
            return
    sent = edit.model_dump(exclude_unset=True, exclude={"id", "delete"})
    identity_changed = any(
        k in sent for k in ("medicine_name_text", "medicine_id", "strength", "dosage_form")
    )
    candidates: list[parsing.Frequency] | None = None
    for key, value in sent.items():
        if key == "frequency_text":
            candidates = parsing.find_frequencies(value or "")
            if len(candidates) == 1:
                drafting.apply_frequency(item, candidates[0], value)
            else:
                item.frequency_code = item.frequency_text = item.per_day = None
                item.as_needed = False
            continue
        if key == "strength" and value:
            value = parsing.parse_strength(value) or value
        setattr(item, key, value)
        item.field_sources[key] = "doctor"
    if identity_changed and "medicine_id" not in sent:
        item.medicine_id = item.generic_name = item.brand_name = None  # rematch from the doctor's words
    item.item_status = "unverified"
    await drafting.assess(session, org_id, item, frequency_candidates=candidates)


async def update(session: AsyncSession, rx: Prescription, user_id: uuid.UUID, data: RxUpdate) -> Prescription:
    lifecycle.ensure_draft(rx)
    content = content_of(rx)
    for edit in data.items:
        await _apply_edit(session, rx.organization_id, content, edit)
    sent = data.model_dump(exclude_unset=True)
    for field in ("diagnosis_text", "general_instructions", "follow_up_text"):
        if field in sent:
            setattr(content, field, (sent[field] or "").strip() or None)
    await _validate_all(session, rx, content)
    rx.content = content.model_dump(mode="json")
    await lifecycle.snapshot(
        session, rx, DOC_TYPE, "human_edit", user_id, data.change_summary or "Edited by doctor"
    )
    return rx


async def resolve(
    session: AsyncSession,
    rx: Prescription,
    user_id: uuid.UUID,
    item_id: str,
    clarification_id: str,
    option: int,
) -> Prescription:
    lifecycle.ensure_draft(rx)
    content = content_of(rx)
    item = _find(content, item_id)
    clar = next((c for c in item.clarifications if c.id == clarification_id), None)
    if clar is None:
        raise NotFound("Question not found")
    if clar.status != "open":
        raise Conflict("This question was already answered.")
    if option >= len(clar.options):
        raise AppError("Choose one of the offered answers, or edit the item.")
    chosen = clar.options[option]
    drafting.apply_patch(item, chosen.patch)
    if chosen.patch.get("_rematch"):
        item.medicine_id = item.generic_name = item.brand_name = None
    clar.status, clar.resolution_label = "resolved", chosen.label
    clar.resolved_by, clar.resolved_at = str(user_id), utcnow()
    item.item_status = "unverified"
    await drafting.assess(session, rx.organization_id, item)
    await _validate_all(session, rx, content)
    rx.content = content.model_dump(mode="json")
    await lifecycle.snapshot(session, rx, DOC_TYPE, "human_edit", user_id, f"Answered: {chosen.label}"[:300])
    return rx


async def verify_item(
    session: AsyncSession, rx: Prescription, user_id: uuid.UUID, item_id: str
) -> Prescription:
    lifecycle.ensure_draft(rx)
    content = content_of(rx)
    item = _find(content, item_id)
    if item.open_clarifications:
        raise Conflict("Answer this item's open questions before verifying it.")
    item.item_status = "verified"
    rx.content = content.model_dump(mode="json")
    await lifecycle.snapshot(
        session, rx, DOC_TYPE, "human_edit", user_id, f"Verified {item.medicine_name_text}"[:300]
    )
    return rx


async def acknowledge(
    session: AsyncSession, rx: Prescription, user_id: uuid.UUID, item_id: str, warning_id: str, reason: str
) -> Prescription:
    lifecycle.ensure_draft(rx)
    content = content_of(rx)
    item = _find(content, item_id)
    warning = next((w for w in item.warnings if w.id == warning_id), None)
    if warning is None:
        raise NotFound("Warning not found")
    warning.acknowledged, warning.override_reason = True, reason.strip()
    warning.acknowledged_by, warning.acknowledged_at = str(user_id), utcnow()
    rx.content = content.model_dump(mode="json")
    await lifecycle.snapshot(session, rx, DOC_TYPE, "human_edit", user_id, f"Override: {warning.code}")
    return rx


# --- approval --------------------------------------------------------------------------------------------


async def approve(session: AsyncSession, rx: Prescription, user_id: uuid.UUID) -> bool:
    """Sign and approve. Returns False on an idempotent replay. Raises ApprovalBlocked with the reasons."""
    if rx.status == "approved":
        return False
    lifecycle.ensure_draft(rx)
    blockers = summary(rx, await doctor_blockers(session, user_id)).blockers
    if blockers:
        raise ApprovalBlocked(" ".join(blockers), extra={"blockers": blockers})
    rx.signed_by, rx.signed_at = user_id, utcnow()
    await lifecycle.approve(session, rx, DOC_TYPE, user_id)  # the DB CHECK re-verifies the gate
    await session.flush()
    await _record_medications(session, rx, user_id)
    rx.pdf_document_id = await _store_pdf(session, rx, user_id)
    return True


async def _record_medications(session: AsyncSession, rx: Prescription, user_id: uuid.UUID) -> None:
    today = date.today()
    for item in content_of(rx).items:
        end = None
        if item.duration_value and item.duration_unit in ("days", "weeks", "months"):
            days = item.duration_value * {"days": 1, "weeks": 7, "months": 30}[item.duration_unit]
            end = today + timedelta(days=int(days))
        dose = f"{item.dose_value:g} {item.dose_unit}" if item.dose_value and item.dose_unit else None
        session.add(
            PatientMedication(
                organization_id=rx.organization_id,
                patient_id=rx.patient_id,
                medicine_id=uuid.UUID(item.medicine_id) if item.medicine_id else None,
                name_text=display_name(item)[:200],
                dose_text=dose,
                route=item.route,
                frequency_text=(item.frequency_text or item.frequency_code),
                status="active",
                start_date=today,
                end_date=end,
                source="prescribed",
                source_document_type="prescription",
                source_document_id=rx.id,
                recorded_by=user_id,
            )
        )


def display_name(item: RxItem) -> str:
    name = item.generic_name or item.medicine_name_text
    brand = f" ({item.brand_name})" if item.brand_name else ""
    strength = f" {item.strength}" if item.strength else ""
    return f"{name}{strength}{brand}"


def directions(item: RxItem) -> str:
    parts = []
    if item.dose_value and item.dose_unit:
        parts.append(f"{item.dose_value:g} {item.dose_unit}{'s' if item.dose_value > 1 else ''}")
    if item.frequency_code:
        words = (
            f" ({item.frequency_text})"
            if item.frequency_text and item.frequency_text.lower() != item.frequency_code.lower()
            else ""
        )
        parts.append(f"{item.frequency_code}{words}")
    if item.route and item.route != "oral":
        parts.append(item.route)
    if item.instructions:
        parts.append(item.instructions)
    if item.duration_unit == "ongoing":
        parts.append("continue")
    elif item.duration_value and item.duration_unit:
        parts.append(f"{item.duration_value:g} {item.duration_unit}")
    return " · ".join(parts)


async def render_pdf(session: AsyncSession, rx: Prescription) -> bytes:
    patient = (await session.execute(select(Patient).where(Patient.id == rx.patient_id))).scalar_one()
    org = (
        await session.execute(select(Organization).where(Organization.id == rx.organization_id))
    ).scalar_one()
    author = (await session.execute(select(User).where(User.id == rx.author_user_id))).scalar_one()
    signer_id = rx.signed_by or rx.author_user_id
    doctor = (await session.execute(select(Doctor).where(Doctor.user_id == signer_id))).scalar_one_or_none()
    signer = (await session.execute(select(User).where(User.id == signer_id))).scalar_one()
    signature = None
    if rx.status == "approved" and doctor and doctor.signature_storage_key and doctor.signature_wrapped_key:
        signature = await get_decrypted(doctor.signature_storage_key, doctor.signature_wrapped_key)
    age, estimated = age_years(patient)
    age_text = f"{'~' if estimated else ''}{age} y" if age is not None else "Age unknown"
    c = content_of(rx)
    allergy_facts = await active_allergies(session, rx.organization_id, rx.patient_id)
    allergies = (
        "; ".join(
            f"{a.substance} ({a.severity})" if a.severity != "unknown" else a.substance for a in allergy_facts
        )
        or "No allergies recorded"
    )
    view = RxView(
        letterhead=await letterhead(session, rx.organization_id),
        organization_name=org.name,
        patient_name=full_name(patient),
        patient_line=f"MRN {patient.mrn} · {age_text} · {patient.gender.title()}",
        prescribed_on=local(rx.approved_at or rx.created_at, await org_zone(session, rx.organization_id)),
        doctor_name=(signer if rx.signed_by else author).full_name,
        doctor_registration=doctor.registration_number if doctor else None,
        lines=[
            RxLineView(
                medicine=(i.generic_name or i.medicine_name_text)
                + (f" ({i.brand_name})" if i.brand_name else ""),
                strength_form=" ".join(p for p in (i.strength, i.dosage_form) if p),
                directions=directions(i),
                quantity=str(i.quantity) if i.quantity is not None else "",
            )
            for i in c.items
        ],
        diagnosis=c.diagnosis_text,
        general_instructions=c.general_instructions,
        follow_up=c.follow_up_text,
        status=rx.status,
        version=rx.current_version,
        content_sha256=lifecycle.content_hash(rx.content),
        approved_at=rx.approved_at,
        signature_image=signature,
        ai_assisted=bool(c.dictations),
        allergies=allergies,
    )
    return render_prescription(view)


async def _store_pdf(session: AsyncSession, rx: Prescription, user_id: uuid.UUID) -> uuid.UUID:
    doc = await store_generated_pdf(
        session,
        organization_id=rx.organization_id,
        patient_id=rx.patient_id,
        pdf=await render_pdf(session, rx),
        title=f"Prescription {rx.approved_at:%d %b %Y}" if rx.approved_at else "Prescription",
        document_type="prescription_pdf",
        source_ref_type="prescription",
        source_ref_id=rx.id,
        source_version=rx.current_version,
        user_id=user_id,
        encounter_id=rx.encounter_id,
        consultation_id=rx.consultation_id,
    )
    return doc.id


async def reject(session: AsyncSession, rx: Prescription, user_id: uuid.UUID, reason: str) -> None:
    await lifecycle.reject(session, rx, DOC_TYPE, user_id, reason)


async def amend(session: AsyncSession, rx: Prescription, user_id: uuid.UUID) -> Prescription:
    """A new draft from an approved prescription. Every item must be verified and signed again."""
    if rx.status != "approved":
        raise Conflict("Only approved prescriptions can be amended.")
    rx.status = "amended"
    content = content_of(rx)
    for item in content.items:
        item.item_status = "needs_clarification" if item.open_clarifications else "unverified"
    new = Prescription(
        organization_id=rx.organization_id,
        patient_id=rx.patient_id,
        author_user_id=user_id,
        consultation_id=rx.consultation_id,
        encounter_id=rx.encounter_id,
        status="draft",
        content=content.model_dump(mode="json"),
        ai_meta=rx.ai_meta,
        amends_prescription_id=rx.id,
    )
    session.add(new)
    await session.flush()
    await lifecycle.snapshot(
        session, new, DOC_TYPE, "amendment", user_id, f"Amendment of prescription {rx.id}"
    )
    return new


# --- templates -------------------------------------------------------------------------------------------

_TEMPLATE_FIELDS: tuple[str, ...] = EDITABLE_FIELDS


async def save_template(
    session: AsyncSession, rx: Prescription, user_id: uuid.UUID, name: str, shared: bool
) -> PrescriptionTemplate:
    items = [{k: getattr(i, k) for k in _TEMPLATE_FIELDS} for i in content_of(rx).items]
    if not items:
        raise AppError("This prescription has no items to save.")
    template = PrescriptionTemplate(
        organization_id=rx.organization_id, owner_user_id=None if shared else user_id, name=name, items=items
    )
    session.add(template)
    await session.flush()
    return template


async def apply_template(
    session: AsyncSession, rx: Prescription, user_id: uuid.UUID, template: PrescriptionTemplate
) -> Prescription:
    lifecycle.ensure_draft(rx)
    content = content_of(rx)
    for data in template.items:
        item = RxItem(
            id=drafting.new_id("it"),
            position=len(content.items),
            provenance="template",
            **{k: v for k, v in data.items() if k in _TEMPLATE_FIELDS},
        )
        item.field_sources = {k: "template" for k in data if data[k] is not None}
        await drafting.assess(session, rx.organization_id, item)  # items arrive unverified, never verified
        content.items.append(item)
    await _validate_all(session, rx, content)
    rx.content = content.model_dump(mode="json")
    await lifecycle.snapshot(
        session, rx, DOC_TYPE, "human_edit", user_id, f"Template applied: {template.name}"[:300]
    )
    return rx


async def list_templates(
    session: AsyncSession, org_id: uuid.UUID, user_id: uuid.UUID
) -> list[PrescriptionTemplate]:
    rows = await session.execute(
        select(PrescriptionTemplate)
        .where(
            PrescriptionTemplate.organization_id == org_id,
            (PrescriptionTemplate.owner_user_id.is_(None)) | (PrescriptionTemplate.owner_user_id == user_id),
        )
        .order_by(PrescriptionTemplate.name)
    )
    return list(rows.scalars().all())


async def get_template(
    session: AsyncSession, org_id: uuid.UUID, user_id: uuid.UUID, template_id: uuid.UUID
) -> PrescriptionTemplate:
    for t in await list_templates(session, org_id, user_id):
        if t.id == template_id:
            return t
    raise NotFound("Template not found")


_SENTENCE = re.compile(r"(?<=[.?!।])\s+|\n+")


def order_sentences(text: str) -> str:
    """The sentences of a doctor's turn that read like a medication order: they name a known medicine or a
    strength/dose, or give a frequency. Questions and advice ("How many days?", "Drink water") are left out,
    so conversation is never parsed as if it were a dictation."""
    keep = []
    for sentence in (part.strip() for part in _SENTENCE.split(text)):
        if not sentence:
            continue
        kinds = {term.kind for term in find_terms(sentence)}
        if kinds & {"drug", "dose"} or parsing.find_frequencies(sentence):
            keep.append(sentence)
    return " ".join(keep)


async def draft_from_consultation(
    session: AsyncSession, c: Consultation, user_id: uuid.UUID
) -> Prescription | None:
    """A prescription draft from what the doctor said during the consultation (their own turns only: what the
    patient says about medicines they already take is history, not an order).

    The doctor's words go through the same parser as a dictation, so every rule holds: fields not grounded in
    what was said are dropped, and anything ambiguous becomes a clarification. Returns None when there is
    nothing to draft (no doctor turns, a draft already exists, or no medicine was named); the caller then
    discards the transaction so no empty prescription is left behind.
    """
    if c.translation_session_id is None:
        return None
    existing = (
        await session.execute(
            select(Prescription.id).where(
                Prescription.organization_id == c.organization_id,
                Prescription.consultation_id == c.id,
                Prescription.status == "draft",
            )
        )
    ).first()
    if existing:
        return None
    turns = (
        (
            await session.execute(
                select(Transcript)
                .where(
                    Transcript.organization_id == c.organization_id,
                    Transcript.translation_session_id == c.translation_session_id,
                    Transcript.speaker_role == "doctor",
                )
                .order_by(Transcript.sequence)
            )
        )
        .scalars()
        .all()
    )
    if not turns:
        return None
    text = "\n".join(order_sentences(t.corrected_text or t.clean_text or t.text) for t in turns).strip()
    if not text:
        return None  # the doctor named no medicine, dose or frequency
    confidences = [t.asr_confidence for t in turns if t.asr_confidence is not None]
    voice = [t for t in turns if t.input_mode == "voice"]
    asr_meta = {
        "provider": voice[0].provider if voice else None,
        "model": voice[0].model if voice else None,
        "is_mock": any(t.is_mock for t in turns),
        "confidence": min(confidences) if confidences else None,
    }
    rx = await create(session, c.organization_id, user_id, c.patient_id, c.id, c.encounter_id)
    rx = await add_dictation(
        session, rx, user_id, text, c.doctor_language, "voice" if voice else "text", asr_meta
    )
    return rx if content_of(rx).items else None
