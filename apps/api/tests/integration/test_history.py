"""Patient history: cited summary and Q&A. Answers are cited and verified, absent data is "not found", and
nothing from another patient (or another organization) ever appears."""

from __future__ import annotations

from typing import Any

import pytest

from app.ai.adapters.mock import MockLLM
from app.ai.interfaces import CitedAnswer, ProviderMeta
from app.ai.interfaces.text import AnswerSegment, Citation
from tests.conftest import Account
from tests.integration.test_prescriptions import _dictate, _if, _patient, _ready_to_sign

P = "/api/v1/patients"


async def _fact(acct: Account, patient_id: str, kind: str, body: dict[str, Any]) -> None:
    r = await acct.client.post(f"{P}/{patient_id}/{kind}", headers=acct.headers, json=body)
    assert r.status_code == 201, r.text


async def _signed_rx(acct: Account, patient_id: str) -> None:
    rx = (
        await acct.client.post("/api/v1/prescriptions", headers=acct.headers, json={"patient_id": patient_id})
    ).json()
    rx = await _dictate(
        acct, rx, "Prescribe Paracetamol 650 mg, one tablet twice daily after food for three days"
    )
    item = rx["content"]["items"][0]
    rx = (
        await acct.client.post(
            f"/api/v1/prescriptions/{rx['id']}/items/{item['id']}/verify", headers={**acct.headers, **_if(rx)}
        )
    ).json()
    r = await acct.client.post(
        f"/api/v1/prescriptions/{rx['id']}/approve", headers={**acct.headers, **_if(rx)}
    )
    assert r.status_code == 200, r.text


async def _ask(acct: Account, patient_id: str, question: str) -> dict[str, Any]:
    r = await acct.client.post(
        f"{P}/{patient_id}/history/ask", headers=acct.headers, json={"question": question}
    )
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture
async def two_patients(doctor: Account) -> tuple[str, str]:
    await _ready_to_sign(doctor)
    a = (await _patient(doctor))["id"]
    await _fact(
        doctor, a, "allergies", {"substance_text": "Penicillin", "severity": "severe", "reaction": "Rash"}
    )
    await _fact(doctor, a, "conditions", {"display_text": "Type 2 diabetes mellitus"})
    await _signed_rx(doctor, a)
    b = (await _patient(doctor))["id"]
    await _fact(doctor, b, "allergies", {"substance_text": "Sulfa drugs", "severity": "moderate"})
    await _fact(doctor, b, "conditions", {"display_text": "Bronchial asthma"})
    return a, b


def _all_text(payload: Any) -> str:
    return str(payload).lower()


async def test_summary_is_cited_and_only_this_patient(doctor: Account, two_patients: tuple[str, str]) -> None:
    a, _ = two_patients
    r = await doctor.client.post(f"{P}/{a}/history/summary", headers=doctor.headers)
    assert r.status_code == 200, r.text
    s = r.json()
    assert any("Penicillin" in i["text"] for i in s["allergies"])
    assert any("paracetamol 650 mg" in i["text"] for i in s["current_medications"])
    assert any("Type 2 diabetes" in i["text"] for i in s["diagnoses"])
    for section in ("allergies", "current_medications", "diagnoses", "timeline"):
        assert all(i["sources"] and i["sources"][0]["record_id"] for i in s[section]), section
    assert s["hospitalizations"] == [] and s["investigations"] == []  # none recorded: empty, not guessed
    text = _all_text(s)
    assert "sulfa" not in text and "asthma" not in text  # the other patient's records never appear


async def test_answers_carry_verified_citations(doctor: Account, two_patients: tuple[str, str]) -> None:
    a, _ = two_patients
    meds = await _ask(doctor, a, "What medications is this patient currently taking?")
    assert meds["not_found"] is False and meds["statements"]
    for statement in meds["statements"]:
        assert statement["citations"]
        for c in statement["citations"]:
            assert c["record_type"] in ("medication", "prescription")
            assert c["quote"]
    assert "paracetamol" in _all_text(meds)
    allergies = await _ask(doctor, a, "Does the patient have any documented allergies?")
    assert any(c["record_type"] == "allergy" for s in allergies["statements"] for c in s["citations"])
    assert "penicillin" in _all_text(allergies) and "sulfa" not in _all_text(allergies)


async def test_absent_data_is_not_found(doctor: Account, two_patients: tuple[str, str]) -> None:
    a, _ = two_patients
    missing = await _ask(doctor, a, "What did the MRI show?")
    assert missing["not_found"] is True and missing["message"] == "Not found in this patient's records."
    # The other patient's condition is never an answer for this one
    other = await _ask(doctor, a, "Is the patient asthmatic?")
    assert other["not_found"] is True and "asthma" not in _all_text(other)


async def test_unverifiable_citations_are_dropped(
    doctor: Account, two_patients: tuple[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    a, _ = two_patients

    async def lying(self: Any, task: str, question: str, documents: list[Any]) -> CitedAnswer:
        real = documents[0]
        return CitedAnswer(
            meta=ProviderMeta(provider="mock", is_mock=True),
            answer="x",
            segments=[
                AnswerSegment(text="Allergic to penicillin.", citations=[Citation(document_id=real.id, quote="Allergy to Penicillin")]),
                AnswerSegment(text="Also allergic to latex.", citations=[Citation(document_id=real.id, quote="Allergy to latex")]),
                AnswerSegment(text="Takes warfarin 5 mg.", citations=[]),
                AnswerSegment(text="Allergy recorded 9 times.", citations=[Citation(document_id=real.id, quote="Allergy to Penicillin")]),
                AnswerSegment(text="From another record.", citations=[Citation(document_id="allergy:not-this-patient", quote="x")]),
            ],
        )  # fmt: skip

    monkeypatch.setattr(MockLLM, "answer_with_citations", lying)
    out = await _ask(doctor, a, "Does the patient have any documented allergies?")
    assert [s["text"] for s in out["statements"]] == ["Allergic to penicillin."]
    assert (
        out["dropped_unverified"] == 3
    )  # invented quote, invented number, foreign record; uncited is not shown


async def test_history_is_tenant_isolated(
    other_org_doctor: Account, doctor: Account, two_patients: tuple[str, str]
) -> None:
    a, _ = two_patients
    r = await other_org_doctor.client.post(f"{P}/{a}/history/summary", headers=other_org_doctor.headers)
    assert r.status_code == 404
    r = await other_org_doctor.client.post(
        f"{P}/{a}/history/ask", headers=other_org_doctor.headers, json={"question": "Any allergies?"}
    )
    assert r.status_code == 404
