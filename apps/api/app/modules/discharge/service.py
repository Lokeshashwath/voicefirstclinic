"""Discharge summaries: record sections from code, AI sections from cited sources, doctor approval."""

from __future__ import annotations

import hashlib
import uuid
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai import service as ai
from app.ai.interfaces import Capability, LLMInputs, ProviderError
from app.ai.service import AICallContext
from app.core.db import get_sessionmaker, set_tenant, utcnow
from app.core.errors import AppError, Conflict, NotFound
from app.core.timefmt import org_zone
from app.jobs.dispatch import enqueue, job
from app.modules.consultations.models import Encounter
from app.modules.discharge import prompt
from app.modules.discharge.models import DischargeSummary
from app.modules.discharge.schemas import (
    AI_SECTIONS,
    RECORD_SECTIONS,
    SECTION_KEYS,
    DDictation,
    DischargeDraft,
    DischargeExtraction,
    DischargeUpdate,
    DItem,
    DSection,
    ExtractedItem,
    SourceRef,
)
from app.modules.discharge.sources import Source, fmt, gather
from app.modules.discharge.validator import allowed_dates_for, validate
from app.modules.documents import lifecycle
from app.modules.documents.service import store_generated_pdf
from app.modules.organizations.branding import letterhead
from app.modules.organizations.models import Organization
from app.modules.patients.models import Patient
from app.modules.patients.service import age_years, full_name
from app.modules.prescriptions.service import doctor_blockers
from app.modules.users.models import Doctor, User
from app.pdf.render import DischargeView, render_discharge
from app.storage.objects import get_decrypted

DOC_TYPE: lifecycle.DocType = "discharge_summary"
log = structlog.get_logger(__name__)


class ApprovalBlocked(AppError):
    status_code, code, title = 409, "approval_blocked", "The discharge summary cannot be approved yet"


def draft_of(ds: DischargeSummary) -> DischargeDraft:
    return DischargeDraft.model_validate(ds.content).normalized()


async def get(
    session: AsyncSession, org_id: uuid.UUID, ds_id: uuid.UUID, *, lock: bool = False
) -> DischargeSummary:
    stmt = select(DischargeSummary).where(
        DischargeSummary.organization_id == org_id, DischargeSummary.id == ds_id
    )
    if lock:
        stmt = stmt.with_for_update()
    ds = (await session.execute(stmt)).scalar_one_or_none()
    if ds is None:
        raise NotFound("Discharge summary not found")
    return ds


async def encounter_of(session: AsyncSession, ds: DischargeSummary) -> Encounter:
    enc = await session.get(Encounter, ds.encounter_id)
    assert enc is not None
    return enc


# --- record sections (code, never the AI) ---------------------------------------------------------------


def _record_item(text: str, ref: SourceRef) -> DItem:
    """Record lines get a stable id (from source and text), so the same line keeps its id across rebuilds."""
    digest = hashlib.sha256(f"{ref.type}|{ref.id}|{text}".encode()).hexdigest()[:12]
    return DItem(id=f"r_{digest}", text=text, sources=[ref], origin="record")


async def refresh_record_sections(
    session: AsyncSession, ds: DischargeSummary, draft: DischargeDraft, doctor_user_id: uuid.UUID
) -> None:
    enc = await encounter_of(session, ds)
    patient = (await session.execute(select(Patient).where(Patient.id == ds.patient_id))).scalar_one()
    enc_ref = SourceRef(type="encounter", id=str(enc.id), label="Admission record")
    patient_ref = SourceRef(type="patient", id=str(patient.id), label="Patient record")
    age, estimated = age_years(patient)
    age_text = f"{'~' if estimated else ''}{age} years" if age is not None else "age not recorded"
    s = draft.sections
    s["patient_information"] = DSection(
        items=[
            _record_item(
                f"{full_name(patient)}, MRN {patient.mrn}, {age_text}, {patient.gender}", patient_ref
            )
        ]
    )
    tz = await org_zone(session, ds.organization_id)
    admission = [_record_item(f"Admitted: {fmt(enc.admitted_at, tz)}", enc_ref)]
    if enc.ward_bed:
        admission.append(_record_item(f"Ward/bed: {enc.ward_bed}", enc_ref))
    if enc.admission_reason:
        admission.append(_record_item(f"Reason for admission: {enc.admission_reason}", enc_ref))
    s["admission_details"] = DSection(items=admission)
    s["discharge_details"] = DSection(
        items=[_record_item(f"Discharged: {fmt(enc.discharged_at, tz)}", enc_ref)]
        if enc.discharged_at
        else []
    )
    if enc.discharge_condition:
        # The recorded condition replaces what the AI drafted; anything the doctor wrote here follows it.
        doctor_written = [i for i in s["discharge_condition"].items if i.origin == "doctor"]
        s["discharge_condition"] = DSection(
            items=[_record_item(enc.discharge_condition, enc_ref), *doctor_written]
        )
    user = (await session.execute(select(User).where(User.id == doctor_user_id))).scalar_one()
    doctor = (
        await session.execute(select(Doctor).where(Doctor.user_id == doctor_user_id))
    ).scalar_one_or_none()
    reg = f", Reg. {doctor.registration_number}" if doctor and doctor.registration_number else ""
    s["doctor_details"] = DSection(
        items=[
            _record_item(
                f"Dr {user.full_name.removeprefix('Dr ')}{reg}",
                SourceRef(type="patient", id=str(doctor_user_id), label="Doctor profile"),
            )
        ]
    )
    draft.normalized()


# --- creating, dictation, generation ---------------------------------------------------------------------


async def create(
    session: AsyncSession, org_id: uuid.UUID, user_id: uuid.UUID, encounter_id: uuid.UUID
) -> DischargeSummary:
    enc = (
        await session.execute(
            select(Encounter).where(Encounter.organization_id == org_id, Encounter.id == encounter_id)
        )
    ).scalar_one_or_none()
    if enc is None or enc.encounter_type != "inpatient":
        raise NotFound("Inpatient admission not found")
    existing = (
        await session.execute(
            select(DischargeSummary.id).where(
                DischargeSummary.organization_id == org_id,
                DischargeSummary.encounter_id == encounter_id,
                DischargeSummary.status == "draft",
            )
        )
    ).scalar_one_or_none()
    if existing:
        raise Conflict(
            "A draft discharge summary already exists for this admission.", extra={"id": str(existing)}
        )
    ds = DischargeSummary(
        organization_id=org_id,
        encounter_id=enc.id,
        patient_id=enc.patient_id,
        author_user_id=user_id,
        status="draft",
        content=DischargeDraft().normalized().model_dump(mode="json"),
        generation_status="idle",
    )
    session.add(ds)
    await session.flush()
    draft = draft_of(ds)
    await refresh_record_sections(session, ds, draft, user_id)
    ds.content = draft.model_dump(mode="json")
    await lifecycle.snapshot(session, ds, DOC_TYPE, "human_edit", user_id, "Created")
    return ds


async def add_dictation(
    session: AsyncSession, ds: DischargeSummary, user_id: uuid.UUID, text: str, input_mode: str
) -> DischargeSummary:
    lifecycle.ensure_draft(ds)
    draft = draft_of(ds)
    draft.dictations.append(
        DDictation(
            id=f"d_{uuid.uuid4().hex[:10]}", text=text.strip(), input_mode=input_mode, created_at=utcnow()
        )
    )
    ds.content = draft.model_dump(mode="json")
    await lifecycle.snapshot(session, ds, DOC_TYPE, "human_edit", user_id, "Discharge instructions dictated")
    return ds


async def start_generation(
    session: AsyncSession, ds: DischargeSummary, user_id: uuid.UUID
) -> DischargeSummary:
    lifecycle.ensure_draft(ds)
    if ds.generation_status in ("pending", "running"):
        raise Conflict("The summary is already being drafted.")
    ds.generation_status, ds.generation_error = "pending", None
    await session.flush()
    await session.commit()  # the job runs in its own transaction and must see the row
    await set_tenant(session, ds.organization_id)  # commit ended the transaction-local tenant binding (RLS)
    await enqueue(
        "discharge.generate", {"id": str(ds.id), "org_id": str(ds.organization_id), "user_id": str(user_id)}
    )
    return ds


def dev_mock_output(sources: dict[str, Source]) -> dict[str, Any]:
    """Development-only stand-in for the LLM: copies sources verbatim into the matching sections."""
    out: dict[str, list[dict[str, Any]]] = {k: [] for k in DischargeExtraction.model_fields}

    def put(section: str, text: str, sid: str) -> None:
        out[section].append(ExtractedItem(text=text, source_ids=[sid]).model_dump())

    note_map = {
        "[Chief complaints]": "chief_complaints",
        "[History of present illness]": "history",
        "[Past medical history]": "history",
        "[Investigations]": "investigations",
        "[Diagnosis]": "admission_diagnosis",
        "[Follow-up instructions]": "follow_up_instructions",
    }
    for sid, s in sources.items():
        if s.ref.type == "encounter" and "Admission diagnosis:" in s.text:
            put("admission_diagnosis", s.text.split("Admission diagnosis:")[1].split(".")[0].strip(), sid)
        elif s.ref.type == "clinical_note":
            for tag, section in note_map.items():
                if s.text.startswith(tag):
                    put(section, s.text.removeprefix(tag).strip(), sid)
        elif s.ref.type == "prescription":
            put("treatment_provided", s.text, sid)
            put("discharge_medications", s.text, sid)
        elif s.ref.type == "dictation":
            for sentence in (p.strip() for p in s.text.replace("\n", ". ").split(".") if p.strip()):
                lower = sentence.lower()
                put(
                    "follow_up_instructions"
                    if ("follow" in lower or "review" in lower)
                    else "hospital_course",
                    sentence,
                    sid,
                )
    return out


async def _draft_sections(
    session: AsyncSession, ds: DischargeSummary, enc: Encounter, draft: DischargeDraft, user_id: uuid.UUID
) -> tuple[dict[str, DSection], dict[str, Any]]:
    tz = await org_zone(session, ds.organization_id)
    sources = await gather(session, ds.organization_id, enc, draft.dictations, tz)
    inputs = LLMInputs(
        instructions=prompt.SYSTEM_PROMPT,
        data=prompt.build_data(sources),
        max_output_tokens=16000,
        mock_output=dev_mock_output(sources),
    )
    ctx = AICallContext(
        organization_id=ds.organization_id,
        user_id=user_id,
        session=session,
        task="discharge_draft",
        language="en",
        resource_type="discharge_summary",
        resource_id=ds.id,
    )
    result = await ai.call(
        Capability.LLM,
        lambda p: p.generate_structured("discharge_draft", DischargeExtraction, inputs),
        ctx=ctx,
    )
    sections, stats = validate(
        result.output, sources, allowed_dates_for(enc.admitted_at, enc.discharged_at, tz)
    )
    meta = {
        "provider": result.meta.provider,
        "model": result.meta.model,
        "is_mock": result.meta.is_mock,
        "prompt_version": prompt.PROMPT_VERSION,
        "latency_ms": result.meta.latency_ms,
        "validation": stats.as_dict(),
        "sources": len(sources),
    }
    return sections, meta


@job("discharge.generate")
async def generate_job(payload: dict[str, Any]) -> None:
    org_id, ds_id, user_id = (uuid.UUID(payload[k]) for k in ("org_id", "id", "user_id"))
    async with get_sessionmaker()() as session:
        await set_tenant(session, org_id)
        ds = await get(session, org_id, ds_id, lock=True)
        if ds.generation_status not in ("pending", "failed"):
            return  # duplicate delivery
        ds.generation_status = "running"
        await session.commit()

    async with get_sessionmaker()() as session:
        await set_tenant(session, org_id)
        ds = await get(session, org_id, ds_id, lock=True)
        enc = await encounter_of(session, ds)
        draft = draft_of(ds)
        try:
            sections, meta = await _draft_sections(session, ds, enc, draft, user_id)
        except (ProviderError, AppError) as exc:
            await session.rollback()
            await set_tenant(session, org_id)
            ds = await get(session, org_id, ds_id, lock=True)
            ds.generation_status = "failed"
            ds.generation_error = (
                exc.detail
                if isinstance(exc, AppError)
                else "The AI service could not draft this summary. Retry, or write it yourself."
            )
            await session.commit()
            log.warning("discharge_generation_failed", error_type=type(exc).__name__)
            return
        for key in AI_SECTIONS:  # doctor-written and doctor-edited items survive a redraft
            kept = [i for i in draft.sections[key].items if i.origin == "doctor" or i.edited_by_doctor]
            draft.sections[key] = DSection(items=[*kept, *sections[key].items])
        await refresh_record_sections(session, ds, draft, ds.author_user_id)
        ds.content = draft.model_dump(mode="json")
        ds.ai_meta = meta
        ds.generation_status = "succeeded"
        await lifecycle.snapshot(
            session, ds, DOC_TYPE, "ai_generated", None, f"Drafted by {meta['provider']}/{meta['model']}"
        )
        await session.commit()


# --- doctor edits and approval -----------------------------------------------------------------------------


async def update(
    session: AsyncSession, ds: DischargeSummary, user_id: uuid.UUID, data: DischargeUpdate
) -> DischargeSummary:
    lifecycle.ensure_draft(ds)
    if ds.generation_status in ("pending", "running"):
        raise Conflict("Wait for the draft to finish before editing.")
    draft = draft_of(ds)
    for key, edits in data.sections.items():
        if key in RECORD_SECTIONS:
            raise AppError(f"'{key}' comes from the patient record. Change the record instead.")
        if key not in SECTION_KEYS:
            raise AppError(f"Unknown section '{key}'.")
        previous = {i.id: i for i in draft.sections[key].items}
        items: list[DItem] = []
        for edit in edits:
            if (edit.id or "").startswith("r_"):
                continue  # a line from the record: rebuilt by code below, never stored from the client
            old = previous.get(edit.id or "")
            if old is None:
                items.append(DItem(id=f"m_{uuid.uuid4().hex[:10]}", text=edit.text.strip(), origin="doctor"))
            elif old.text != edit.text.strip():
                items.append(old.model_copy(update={"text": edit.text.strip(), "edited_by_doctor": True}))
            else:
                items.append(old)
        draft.sections[key] = DSection(items=items)
    await refresh_record_sections(session, ds, draft, ds.author_user_id)
    ds.content = draft.model_dump(mode="json")
    await lifecycle.snapshot(
        session, ds, DOC_TYPE, "human_edit", user_id, data.change_summary or "Edited by doctor"
    )
    return ds


async def blockers(session: AsyncSession, ds: DischargeSummary, user_id: uuid.UUID) -> list[str]:
    if ds.status != "draft":
        return []
    enc = await encounter_of(session, ds)
    found: list[str] = []
    if ds.generation_status in ("idle", "pending", "running"):
        found.append(
            "Draft the summary first."
            if ds.generation_status == "idle"
            else "The draft is still being written."
        )
    if enc.discharged_at is None:
        found.append("Record the discharge (date and condition) on the admission.")
    return found + await doctor_blockers(session, user_id)


async def approve(session: AsyncSession, ds: DischargeSummary, user_id: uuid.UUID) -> bool:
    if ds.status == "approved":
        return False
    lifecycle.ensure_draft(ds)
    found = await blockers(session, ds, user_id)
    if found:
        raise ApprovalBlocked(" ".join(found), extra={"blockers": found})
    draft = draft_of(ds)
    await refresh_record_sections(session, ds, draft, user_id)  # signer's details; dates from the record
    ds.content = draft.model_dump(mode="json")
    ds.signed_by, ds.signed_at = user_id, utcnow()
    await lifecycle.approve(session, ds, DOC_TYPE, user_id)
    await session.flush()
    doc = await store_generated_pdf(
        session,
        organization_id=ds.organization_id,
        patient_id=ds.patient_id,
        pdf=await render_pdf(session, ds),
        title=f"Discharge summary {ds.approved_at:%d %b %Y}" if ds.approved_at else "Discharge summary",
        document_type="discharge_pdf",
        source_ref_type="discharge_summary",
        source_ref_id=ds.id,
        source_version=ds.current_version,
        user_id=user_id,
        encounter_id=ds.encounter_id,
    )
    ds.pdf_document_id = doc.id
    return True


async def reject(session: AsyncSession, ds: DischargeSummary, user_id: uuid.UUID, reason: str) -> None:
    await lifecycle.reject(session, ds, DOC_TYPE, user_id, reason)


async def amend(session: AsyncSession, ds: DischargeSummary, user_id: uuid.UUID) -> DischargeSummary:
    if ds.status != "approved":
        raise Conflict("Only approved discharge summaries can be amended.")
    ds.status = "amended"
    new = DischargeSummary(
        organization_id=ds.organization_id,
        encounter_id=ds.encounter_id,
        patient_id=ds.patient_id,
        author_user_id=user_id,
        status="draft",
        content=ds.content,
        ai_meta=ds.ai_meta,
        generation_status="succeeded",
        amends_id=ds.id,
    )
    session.add(new)
    await session.flush()
    await lifecycle.snapshot(
        session, new, DOC_TYPE, "amendment", user_id, f"Amendment of discharge summary {ds.id}"
    )
    return new


async def render_pdf(session: AsyncSession, ds: DischargeSummary) -> bytes:
    from app.modules.discharge.schemas import SECTIONS

    org = (
        await session.execute(select(Organization).where(Organization.id == ds.organization_id))
    ).scalar_one()
    signature = None
    if ds.status == "approved" and ds.signed_by:
        doctor = (
            await session.execute(select(Doctor).where(Doctor.user_id == ds.signed_by))
        ).scalar_one_or_none()
        if doctor and doctor.signature_storage_key and doctor.signature_wrapped_key:
            signature = await get_decrypted(doctor.signature_storage_key, doctor.signature_wrapped_key)
    draft = draft_of(ds)
    view = DischargeView(
        letterhead=await letterhead(session, ds.organization_id),
        organization_name=org.name,
        sections=[(title, [i.text for i in draft.sections[key].items]) for key, title in SECTIONS],
        status=ds.status,
        version=ds.current_version,
        content_sha256=lifecycle.content_hash(ds.content),
        approved_at=ds.approved_at,
        signature_image=signature,
        ai_assisted=bool(ds.ai_meta),
    )
    return render_discharge(view)
