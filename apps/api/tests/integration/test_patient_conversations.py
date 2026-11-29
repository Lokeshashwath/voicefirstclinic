"""Conversations started from a patient's page are saved in that patient's record."""

from __future__ import annotations

from typing import Any

from sqlalchemy import text

from tests.conftest import Account, invite_and_activate, synthetic_patient

API = "/api/v1"


async def _patient(acct: Account) -> str:
    r = await acct.client.post(
        f"{API}/patients?confirm_not_duplicate=true", headers=acct.headers, json=synthetic_patient()
    )
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


async def _conversation(acct: Account, patient_id: str) -> str:
    r = await acct.client.post(
        f"{API}/translation/sessions",
        headers=acct.headers,
        json={"doctor_language": "en", "patient_id": patient_id},  # patient language: auto-detect
    )
    assert r.status_code == 201, r.text
    sid = str(r.json()["id"])
    await acct.client.post(
        f"{API}/translation/sessions/{sid}/consent",
        headers=acct.headers,
        json={"granted": True, "language_presented": "kn"},
    )
    r = await acct.client.post(
        f"{API}/translation/sessions/{sid}/text",
        headers=acct.headers,
        json={"speaker_role": "auto", "text": "ನನಗೆ ಜ್ವರ ಇದೆ"},
    )
    assert r.status_code == 200, r.text
    return sid


async def test_the_record_lists_its_conversations_for_every_clinician(
    doctor: Account, owner_conn: Any
) -> None:
    patient = await _patient(doctor)
    other_patient = await _patient(doctor)
    mine = await _conversation(doctor, patient)
    await _conversation(doctor, other_patient)
    r = await doctor.client.post(
        f"{API}/consultations",
        headers=doctor.headers,
        json={"patient_id": patient, "doctor_language": "en", "patient_language": "kn"},
    )
    # the consultation's own translation session belongs to the consultation, not to this list
    assert r.status_code == 201, r.text

    colleague = await invite_and_activate(doctor, ["doctor"])
    r = await colleague.client.get(
        f"{API}/translation/sessions", headers=colleague.headers, params={"patient_id": patient}
    )
    assert r.status_code == 200, r.text
    rows = r.json()
    assert [s["id"] for s in rows] == [mine]
    assert rows[0]["patient_id"] == patient and rows[0]["turn_count"] == 1

    # the colleague can open it, and their own list (no patient filter) stays their own
    r = await colleague.client.get(f"{API}/translation/sessions/{mine}/transcript", headers=colleague.headers)
    assert r.status_code == 200, r.text
    r = await colleague.client.get(f"{API}/translation/sessions", headers=colleague.headers)
    assert r.json() == []

    # reading a patient's conversations is audited against the patient
    count = (
        await owner_conn.execute(
            text(
                "SELECT count(*) FROM audit_logs WHERE action = 'patient.conversations.read' "
                "AND patient_id = :p AND actor_user_id = :u"
            ),
            {"p": patient, "u": colleague.user["id"]},
        )
    ).scalar_one()
    assert count == 1

    # and it appears on the patient's timeline
    r = await doctor.client.get(f"{API}/patients/{patient}/timeline", headers=doctor.headers)
    events = [e for e in r.json() if e["type"] == "conversation"]
    assert [e["resource_id"] for e in events] == [mine]


async def test_another_organization_sees_nothing(doctor: Account, other_org_doctor: Account) -> None:
    patient = await _patient(doctor)
    await _conversation(doctor, patient)
    r = await other_org_doctor.client.get(
        f"{API}/translation/sessions", headers=other_org_doctor.headers, params={"patient_id": patient}
    )
    assert r.status_code == 200 and r.json() == []
    r = await other_org_doctor.client.post(
        f"{API}/translation/sessions",
        headers=other_org_doctor.headers,
        json={"doctor_language": "en", "patient_id": patient},
    )
    assert r.status_code == 404
