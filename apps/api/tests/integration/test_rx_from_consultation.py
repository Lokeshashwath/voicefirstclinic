"""After a conversation: the clinical note and a prescription are drafted for the doctor to check and approve."""

from __future__ import annotations

from typing import Any

from sqlalchemy import text

from app.jobs.dispatch import drain
from tests.conftest import Account, synthetic_patient

API = "/api/v1"


async def _conversation(acct: Account, **body: Any) -> dict[str, Any]:
    r = await acct.client.post(
        f"{API}/patients?confirm_not_duplicate=true", headers=acct.headers, json=synthetic_patient()
    )
    assert r.status_code == 201, r.text
    r = await acct.client.post(
        f"{API}/consultations",
        headers=acct.headers,
        json={"patient_id": r.json()["id"], "doctor_language": "en", "patient_language": "kn", **body},
    )
    assert r.status_code == 201, r.text
    c = r.json()
    await acct.client.post(
        f"{API}/consultations/{c['id']}/consent",
        headers=acct.headers,
        json={"granted": True, "language_presented": "kn"},
    )
    r = await acct.client.post(f"{API}/consultations/{c['id']}/start", headers=acct.headers)
    assert r.status_code == 200, r.text
    return dict(r.json())


async def _say(acct: Account, c: dict[str, Any], role: str, words: str) -> dict[str, Any]:
    r = await acct.client.post(
        f"{API}/translation/sessions/{c['translation_session_id']}/text",
        headers=acct.headers,
        json={"speaker_role": role, "text": words},
    )
    assert r.status_code == 200, r.text
    return dict(r.json())


async def _stop(acct: Account, c: dict[str, Any]) -> dict[str, Any]:
    r = await acct.client.post(f"{API}/consultations/{c['id']}/stop", headers=acct.headers, json={})
    assert r.status_code == 200, r.text
    await drain()
    return dict(r.json())


async def _prescriptions(acct: Account, c: dict[str, Any]) -> list[dict[str, Any]]:
    r = await acct.client.get(
        f"{API}/prescriptions", headers=acct.headers, params={"consultation_id": c["id"]}
    )
    assert r.status_code == 200, r.text
    return list(r.json())


async def test_stop_drafts_note_and_prescription_from_the_doctors_words(
    doctor: Account, owner_conn: Any
) -> None:
    c = await _conversation(doctor, auto_detect=True)
    session = (
        await doctor.client.get(
            f"{API}/translation/sessions/{c['translation_session_id']}", headers=doctor.headers
        )
    ).json()
    assert session["auto_detect"] is True and session["patient_language"] is None

    await _say(doctor, c, "auto", "ನನಗೆ ಜ್ವರ ಇದೆ")  # patient, detected from Kannada
    await _say(doctor, c, "patient", "I take metformin 500 mg daily")  # history, not an order
    await _say(doctor, c, "doctor", "Take paracetamol 650 mg tablet twice daily for 3 days")
    stopped = await _stop(doctor, c)

    note = (await doctor.client.get(f"{API}/scribe/{stopped['note_id']}", headers=doctor.headers)).json()
    assert note["status"] == "draft" and note["generation_status"] == "succeeded"

    rxs = await _prescriptions(doctor, c)
    assert len(rxs) == 1
    rx = rxs[0]
    assert rx["status"] == "draft"  # nothing is final until the doctor approves it
    names = [i["medicine_name_text"].lower() for i in rx["content"]["items"]]
    assert any("paracetamol" in n for n in names)
    assert not any("metformin" in n for n in names)  # the patient's own medicines are not prescribed
    assert rx["content"]["dictations"][0]["text"] == "Take paracetamol 650 mg tablet twice daily for 3 days"

    actor_type = (
        await owner_conn.execute(
            text("SELECT actor_type FROM audit_logs WHERE action = 'prescription.draft_from_consultation' "
                 "AND resource_id = :r"),
            {"r": rx["id"]},
        )
    ).scalar_one()  # fmt: skip
    assert actor_type == "ai_job"


async def test_no_medicine_named_no_prescription(doctor: Account) -> None:
    c = await _conversation(doctor)
    await _say(doctor, c, "patient", "ನನಗೆ ಜ್ವರ ಇದೆ")
    await _say(doctor, c, "doctor", "How many days?")
    await _stop(doctor, c)
    assert await _prescriptions(doctor, c) == []


async def test_when_declined_nothing_is_drafted(doctor: Account) -> None:
    c = await _conversation(doctor)
    await _say(doctor, c, "doctor", "Take paracetamol 650 mg twice daily for 3 days")
    r = await doctor.client.post(
        f"{API}/consultations/{c['id']}/stop",
        headers=doctor.headers,
        json={"draft_prescription": False},
    )
    assert r.status_code == 200, r.text
    await drain()
    assert await _prescriptions(doctor, c) == []
