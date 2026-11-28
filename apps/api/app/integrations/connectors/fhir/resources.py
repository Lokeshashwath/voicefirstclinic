# ruff: noqa: N815  (field names are the FHIR JSON element names)
"""FHIR R4 <-> canonical mapping.

Inbound resources are validated against strict subset models (the fields we read, with their R4 types and
value sets). A resource that fails validation is rejected and counted, never partially imported.
Outbound resources are built from canonical documents only.
"""

from __future__ import annotations

import base64
import html
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.integrations.canonical import (
    CanonicalAllergy,
    CanonicalClinicalDocument,
    CanonicalCondition,
    CanonicalEncounter,
    CanonicalMedicationRequest,
    CanonicalMedicationStatement,
    CanonicalObservation,
    CanonicalPatient,
    Identifier,
)

LOINC = "http://loinc.org"
DOC_LOINC: dict[str, tuple[str, str]] = {
    "clinical_note": ("11488-4", "Consult note"),
    "prescription": ("57833-6", "Prescription for medication"),
    "discharge_summary": ("18842-5", "Discharge summary"),
}


class _R(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)


class Coding(_R):
    system: str | None = None
    code: str | None = None
    display: str | None = None


class CodeableConcept(_R):
    coding: list[Coding] = Field(default_factory=list)
    text: str | None = None

    def label(self) -> str | None:
        if self.text:
            return self.text.strip() or None
        for c in self.coding:
            if c.display:
                return c.display
        for c in self.coding:
            if c.code:
                return c.code
        return None

    def first_code(self) -> tuple[str | None, str | None]:
        for c in self.coding:
            if c.code:
                return c.code, c.system
        return None, None

    def status_code(self) -> str | None:
        return next((c.code for c in self.coding if c.code), None)


class FIdentifier(_R):
    system: str | None = None
    value: str | None = None


class HumanName(_R):
    family: str | None = None
    given: list[str] = Field(default_factory=list)
    text: str | None = None
    use: str | None = None


class ContactPoint(_R):
    system: str | None = None
    value: str | None = None


class Quantity(_R):
    value: float | None = None
    unit: str | None = None


class Period(_R):
    start: datetime | None = None
    end: datetime | None = None


class Reference(_R):
    reference: str | None = None


class FPatient(_R):
    resourceType: Literal["Patient"]
    id: str = Field(min_length=1, max_length=64)
    identifier: list[FIdentifier] = Field(default_factory=list)
    name: list[HumanName] = Field(default_factory=list)
    birthDate: date | None = None
    gender: Literal["male", "female", "other", "unknown"] | None = None
    telecom: list[ContactPoint] = Field(default_factory=list)


class Reaction(_R):
    manifestation: list[CodeableConcept] = Field(default_factory=list)
    severity: Literal["mild", "moderate", "severe"] | None = None


class FAllergy(_R):
    resourceType: Literal["AllergyIntolerance"]
    id: str
    code: CodeableConcept
    clinicalStatus: CodeableConcept | None = None
    verificationStatus: CodeableConcept | None = None
    reaction: list[Reaction] = Field(default_factory=list)


class FCondition(_R):
    resourceType: Literal["Condition"]
    id: str
    code: CodeableConcept
    clinicalStatus: CodeableConcept | None = None
    onsetDateTime: datetime | date | None = None


class Dosage(_R):
    text: str | None = None
    route: CodeableConcept | None = None


class FMedicationStatement(_R):
    resourceType: Literal["MedicationStatement"]
    id: str
    status: str
    medicationCodeableConcept: CodeableConcept
    dosage: list[Dosage] = Field(default_factory=list)


class FMedicationRequest(_R):
    resourceType: Literal["MedicationRequest"]
    id: str
    status: str
    medicationCodeableConcept: CodeableConcept
    dosageInstruction: list[Dosage] = Field(default_factory=list)


class FObservation(_R):
    resourceType: Literal["Observation"]
    id: str
    status: str
    code: CodeableConcept
    valueQuantity: Quantity | None = None
    valueString: str | None = None
    valueCodeableConcept: CodeableConcept | None = None
    effectiveDateTime: datetime | None = None


class FEncounter(_R):
    resourceType: Literal["Encounter"]
    id: str
    status: str
    class_: Coding | None = Field(default=None, alias="class")
    period: Period | None = None
    reasonCode: list[CodeableConcept] = Field(default_factory=list)


def _source(connection_id: str) -> str:
    return f"ehr:{connection_id}"


def patient_from_fhir(raw: dict[str, Any], connection_id: str) -> CanonicalPatient:
    p = FPatient.model_validate(raw)
    name = next((n for n in p.name if n.use in (None, "official", "usual")), p.name[0] if p.name else None)
    given = " ".join(name.given).strip() if name and name.given else ""
    family = name.family if name else None
    if not given and name and name.text:
        parts = name.text.split()
        given, family = parts[0], (" ".join(parts[1:]) or family)
    if not given:
        raise ValueError("Patient has no usable name")
    phone = next((t.value for t in p.telecom if t.system == "phone" and t.value), None)
    return CanonicalPatient(
        identifiers=[
            Identifier(system=i.system or "urn:unknown", value=i.value) for i in p.identifier if i.value
        ][:10],
        external_id=p.id,
        given_name=given[:100],
        family_name=(family or None) and family[:100],
        birth_date=p.birthDate,
        gender=p.gender or "unknown",
        phone=phone[:40] if phone else None,
        source=_source(connection_id),
    )


def allergy_from_fhir(raw: dict[str, Any], connection_id: str) -> CanonicalAllergy:
    a = FAllergy.model_validate(raw)
    substance = a.code.label()
    if not substance:
        raise ValueError("AllergyIntolerance has no substance")
    code, system = a.code.first_code()
    reactions = [m.label() for r in a.reaction for m in r.manifestation if m.label()]
    severity = next((r.severity for r in a.reaction if r.severity), None) or "unknown"
    clinical = (a.clinicalStatus.status_code() if a.clinicalStatus else None) or "active"
    verification = (a.verificationStatus.status_code() if a.verificationStatus else None) or "unconfirmed"
    return CanonicalAllergy.model_validate(
        {
            "external_id": a.id,
            "substance": substance[:200],
            "code": code,
            "code_system": system,
            "reaction": ", ".join(r for r in reactions if r)[:300] or None,
            "severity": severity,
            "clinical_status": clinical,
            "verification_status": verification,
            "source": _source(connection_id),
        }
    )


def condition_from_fhir(raw: dict[str, Any], connection_id: str) -> CanonicalCondition:
    c = FCondition.model_validate(raw)
    display = c.code.label()
    if not display:
        raise ValueError("Condition has no code")
    code, system = c.code.first_code()
    onset = c.onsetDateTime.date() if isinstance(c.onsetDateTime, datetime) else c.onsetDateTime
    return CanonicalCondition.model_validate(
        {
            "external_id": c.id,
            "display": display[:300],
            "code": code,
            "code_system": system,
            "clinical_status": (c.clinicalStatus.status_code() if c.clinicalStatus else None) or "active",
            "onset_date": onset,
            "source": _source(connection_id),
        }
    )


_MED_STATUS = {"active": "active", "completed": "completed", "stopped": "stopped", "on-hold": "on-hold"}


def medication_from_fhir(raw: dict[str, Any], connection_id: str) -> CanonicalMedicationStatement:
    if raw.get("resourceType") == "MedicationRequest":
        r = FMedicationRequest.model_validate(raw)
        concept, dosage, status = r.medicationCodeableConcept, r.dosageInstruction, r.status
    else:
        s = FMedicationStatement.model_validate(raw)
        concept, dosage, status = s.medicationCodeableConcept, s.dosage, s.status
    name = concept.label()
    if not name:
        raise ValueError("Medication has no name")
    d = dosage[0] if dosage else None
    return CanonicalMedicationStatement(
        external_id=str(raw["id"]),
        name=name[:200],
        dose=(d.text[:100] if d and d.text else None),
        route=(d.route.label() if d and d.route else None),
        status=_MED_STATUS.get(status, "unknown"),
        source=_source(connection_id),
    )


def observation_from_fhir(raw: dict[str, Any], connection_id: str) -> CanonicalObservation:
    o = FObservation.model_validate(raw)
    display = o.code.label()
    if not display:
        raise ValueError("Observation has no code")
    code, system = o.code.first_code()
    return CanonicalObservation(
        external_id=o.id,
        display=display[:200],
        code=code,
        code_system=system,
        value_text=o.valueString or (o.valueCodeableConcept.label() if o.valueCodeableConcept else None),
        value_quantity=o.valueQuantity.value if o.valueQuantity else None,
        unit=o.valueQuantity.unit if o.valueQuantity else None,
        effective_at=o.effectiveDateTime,
        source=_source(connection_id),
    )


_ENC_CLASS = {"AMB": "outpatient", "IMP": "inpatient", "ACUTE": "inpatient", "EMER": "emergency"}


def encounter_from_fhir(raw: dict[str, Any], connection_id: str) -> CanonicalEncounter:
    e = FEncounter.model_validate(raw)
    kind = _ENC_CLASS.get((e.class_.code or "").upper(), "other") if e.class_ else "other"
    return CanonicalEncounter.model_validate(
        {
            "external_id": e.id,
            "encounter_type": kind,
            "status": e.status,
            "start": e.period.start if e.period else None,
            "end": e.period.end if e.period else None,
            "reason": next((r.label() for r in e.reasonCode if r.label()), None),
            "source": _source(connection_id),
        }
    )


def validation_reason(exc: Exception) -> str:
    """Field names only: never echo values from an inbound payload."""
    if isinstance(exc, ValidationError):
        return (
            "invalid " + ", ".join(sorted({".".join(str(p) for p in e["loc"]) for e in exc.errors()}))[:200]
        )
    return str(exc)[:200]


# --- outbound --------------------------------------------------------------------------------------


def identifier_system(org_id: str, doc_type: str) -> str:
    return f"urn:clinicalcopilot:{org_id}:{doc_type}"


def _narrative(doc: CanonicalClinicalDocument) -> str:
    parts = [f"<h1>{html.escape(doc.title)}</h1>"]
    for s in doc.sections:
        if s.lines:
            items = "".join(f"<li>{html.escape(line)}</li>" for line in s.lines)
            parts.append(f"<h2>{html.escape(s.title)}</h2><ul>{items}</ul>")
    return '<div xmlns="http://www.w3.org/1999/xhtml">' + "".join(parts) + "</div>"


def _type(doc: CanonicalClinicalDocument) -> dict[str, Any]:
    code, display = DOC_LOINC[doc.doc_type]
    return {"coding": [{"system": LOINC, "code": code, "display": display}], "text": display}


def _practitioner(doc: CanonicalClinicalDocument) -> dict[str, Any]:
    res: dict[str, Any] = {"resourceType": "Practitioner", "name": [{"text": doc.author.name}]}
    if doc.author.registration_number:
        res["identifier"] = [
            {"system": "urn:clinicalcopilot:medical-registration", "value": doc.author.registration_number}
        ]
    return res


def _relates(doc: CanonicalClinicalDocument, org_id: str) -> list[dict[str, Any]]:
    if not doc.amends_ref:
        return []
    return [
        {
            "code": "replaces",
            "targetIdentifier": {"system": identifier_system(org_id, doc.doc_type), "value": doc.amends_ref},
        }
    ]


def composition_bundle(
    doc: CanonicalClinicalDocument, org_id: str, key_value: str, patient_ref: str, base: str
) -> dict[str, Any]:
    system = identifier_system(org_id, doc.doc_type)
    composition: dict[str, Any] = {
        "resourceType": "Composition",
        "identifier": {"system": system, "value": key_value},
        "status": "final",
        "type": _type(doc),
        "subject": {"reference": patient_ref},
        "date": doc.approved_at.isoformat(),
        "author": [{"reference": "urn:uuid:author"}],
        "title": doc.title,
        "language": doc.language,
        "text": {"status": "generated", "div": _narrative(doc)},
        "section": [
            {
                "title": s.title,
                "text": {
                    "status": "generated",
                    "div": '<div xmlns="http://www.w3.org/1999/xhtml"><ul>'
                    + "".join(f"<li>{html.escape(line)}</li>" for line in s.lines)
                    + "</ul></div>",
                },
            }
            for s in doc.sections
            if s.lines
        ],
    }
    relates = [{"code": r["code"], "targetIdentifier": r["targetIdentifier"]} for r in _relates(doc, org_id)]
    if relates:
        composition["relatesTo"] = relates
    patient_id = patient_ref.split("/", 1)[1]
    return {
        "resourceType": "Bundle",
        "type": "document",
        "identifier": {"system": system, "value": key_value},
        "timestamp": doc.approved_at.isoformat(),
        "entry": [
            {"fullUrl": "urn:uuid:composition", "resource": composition},
            {
                "fullUrl": f"{base.rstrip('/')}/{patient_ref}",
                "resource": {"resourceType": "Patient", "id": patient_id},
            },
            {"fullUrl": "urn:uuid:author", "resource": _practitioner(doc)},
        ],
    }


def document_reference(
    doc: CanonicalClinicalDocument, org_id: str, key_value: str, patient_ref: str
) -> dict[str, Any]:
    if not doc.pdf:
        raise ValueError("A DocumentReference needs the approved PDF")
    res: dict[str, Any] = {
        "resourceType": "DocumentReference",
        "identifier": [{"system": identifier_system(org_id, doc.doc_type), "value": key_value}],
        "status": "current",
        "docStatus": "final",
        "type": _type(doc),
        "subject": {"reference": patient_ref},
        "date": doc.approved_at.isoformat(),
        "author": [{"display": doc.author.name}],
        "description": doc.title,
        "content": [
            {
                "attachment": {
                    "contentType": "application/pdf",
                    "language": doc.language,
                    "data": base64.b64encode(doc.pdf).decode(),
                    "title": f"{doc.title}.pdf",
                    "creation": doc.approved_at.isoformat(),
                }
            }
        ],
    }
    relates = [
        {"code": "replaces", "target": {"identifier": r["targetIdentifier"]}} for r in _relates(doc, org_id)
    ]
    if relates:
        res["relatesTo"] = relates
    return res


def medication_request(
    item: CanonicalMedicationRequest,
    doc: CanonicalClinicalDocument,
    org_id: str,
    key_value: str,
    patient_ref: str,
) -> dict[str, Any]:
    dosage: dict[str, Any] = {"text": item.directions_text}
    if item.as_needed:
        dosage["asNeededBoolean"] = True
    if item.route:
        dosage["route"] = {"text": item.route}
    if item.dose_value is not None and item.dose_unit:
        dosage["doseAndRate"] = [{"doseQuantity": {"value": item.dose_value, "unit": item.dose_unit}}]
    if item.per_day and not item.as_needed:
        if item.per_day >= 1 and float(item.per_day).is_integer():
            repeat = {"frequency": int(item.per_day), "period": 1, "periodUnit": "d"}
        elif item.per_day < 1:
            repeat = {"frequency": 1, "period": round(1 / item.per_day, 2), "periodUnit": "d"}
        else:
            repeat = {}
        if repeat:
            dosage["timing"] = {"repeat": repeat}
    res: dict[str, Any] = {
        "resourceType": "MedicationRequest",
        "identifier": [
            {"system": identifier_system(org_id, "prescription_item"), "value": f"{key_value}:{item.item_id}"}
        ],
        "groupIdentifier": {"system": identifier_system(org_id, doc.doc_type), "value": key_value},
        "status": "active",
        "intent": "order",
        "subject": {"reference": patient_ref},
        "authoredOn": doc.approved_at.isoformat(),
        "requester": {"display": doc.author.name},
        "medicationCodeableConcept": {"text": item.name},
        "dosageInstruction": [dosage],
    }
    dispense: dict[str, Any] = {}
    if item.quantity:
        dispense["quantity"] = {"value": item.quantity}
    if item.duration_value and item.duration_unit in ("days", "weeks", "months"):
        dispense["expectedSupplyDuration"] = {"value": item.duration_value, "unit": item.duration_unit}
    if dispense:
        res["dispenseRequest"] = dispense
    return res
