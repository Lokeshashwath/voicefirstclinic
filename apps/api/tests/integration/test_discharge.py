"""Workflow D: admission → dictation → AI draft from cited sources → edit → discharge → approve → PDF."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from app.core.timefmt import fmt, zone
from app.jobs.dispatch import drain
from tests.conftest import Account
from tests.integration.test_prescriptions import _dictate, _if, _patient, _ready_to_sign

API = "/api/v1/discharge"
IST = zone("Asia/Kolkata")  # the organization default
ADMITTED = (datetime.now(UTC) - timedelta(days=4)).replace(microsecond=0)


async def _admit(acct: Account, patient_id: str) -> dict[str, Any]:
    r = await acct.client.post(
        "/api/v1/encounters",
        headers=acct.headers,
        json={"patient_id": patient_id, "admitted_at": ADMITTED.isoformat(), "ward_bed": "Ward 3, Bed 12",
              "admission_reason": "High fever and dehydration", "admission_diagnosis_text": "Acute gastroenteritis"},
    )  # fmt: skip
    assert r.status_code == 201, r.text
    return r.json()


async def _approved_rx(acct: Account, patient_id: str, encounter_id: str) -> None:
    r = await acct.client.post(
        "/api/v1/prescriptions",
        headers=acct.headers,
        json={"patient_id": patient_id, "encounter_id": encounter_id},
    )
    rx = await _dictate(
        acct, r.json(), "Prescribe Paracetamol 650 mg, one tablet twice daily after food for three days"
    )
    item = rx["content"]["items"][0]
    rx = (await acct.client.post(f"{API.replace('discharge', 'prescriptions')}/{rx['id']}/items/{item['id']}/verify",
                                 headers={**acct.headers, **_if(rx)})).json()  # fmt: skip
    r = await acct.client.post(
        f"/api/v1/prescriptions/{rx['id']}/approve", headers={**acct.headers, **_if(rx)}
    )
    assert r.status_code == 200, r.text


async def _section(ds: dict[str, Any], key: str) -> list[str]:
    return [i["text"] for i in ds["content"]["sections"][key]["items"]]


async def test_workflow_d(doctor: Account) -> None:
    await _ready_to_sign(doctor)
    p = await _patient(doctor)
    enc = await _admit(doctor, p["id"])
    await _approved_rx(doctor, p["id"], enc["id"])

    r = await doctor.client.post(API, headers=doctor.headers, json={"encounter_id": enc["id"]})
    assert r.status_code == 201, r.text
    ds = r.json()
    # Record sections come from the record immediately; dates are never written by the AI
    admitted = fmt(ADMITTED, IST)  # local time with its zone, e.g. "26 Nov 2026 09:30 IST"
    assert f"Admitted: {admitted}" in await _section(ds, "admission_details")
    assert ds["content"]["sections"]["discharge_details"]["status"] == "not_documented"
    assert "Draft the summary first." in ds["blockers"]
    again = await doctor.client.post(API, headers=doctor.headers, json={"encounter_id": enc["id"]})
    assert again.status_code == 409  # one draft per admission

    r = await doctor.client.post(
        f"{API}/{ds['id']}/dictation",
        headers={**doctor.headers, **_if(ds)},
        json={
            "text": "Fever settled on the third day and oral intake improved. Follow up in OPD after one week."
        },
    )
    assert r.status_code == 200, r.text
    ds = r.json()
    r = await doctor.client.post(f"{API}/{ds['id']}/generate", headers={**doctor.headers, **_if(ds)})
    assert r.status_code == 202, r.text
    await drain()
    ds = (await doctor.client.get(f"{API}/{ds['id']}", headers=doctor.headers)).json()
    assert ds["generation_status"] == "succeeded", ds["generation_error"]
    sections = ds["content"]["sections"]
    assert "Acute gastroenteritis" in await _section(ds, "admission_diagnosis")
    meds = sections["discharge_medications"]["items"]
    assert meds and meds[0]["text"].lower().startswith("paracetamol 650 mg")
    assert {s["type"] for s in meds[0]["sources"]} == {"prescription"}
    assert any("Fever settled" in t for t in await _section(ds, "hospital_course"))
    assert any("Follow up in OPD" in t for t in await _section(ds, "follow_up_instructions"))
    assert sections["investigations"]["status"] == "not_documented"  # nothing recorded, nothing invented
    assert ds["ai_meta"]["is_mock"] is True and ds["ai_meta"]["prompt_version"] == "discharge_draft/v1"

    # Record sections cannot be edited as text
    bad = await doctor.client.put(
        f"{API}/{ds['id']}", headers={**doctor.headers, **_if(ds)},
        json={"sections": {"admission_details": [{"text": "Admitted 01 Jan 2020"}]}},
    )  # fmt: skip
    assert bad.status_code == 400
    # The doctor edits the hospital course; the edit survives a redraft
    course = sections["hospital_course"]["items"]
    r = await doctor.client.put(
        f"{API}/{ds['id']}", headers={**doctor.headers, **_if(ds)},
        json={"sections": {"hospital_course": [{"id": course[0]["id"], "text": "Afebrile from day 3; IV fluids stopped."},
                                               {"text": "Ambulant and tolerating diet."}]}},
    )  # fmt: skip
    assert r.status_code == 200, r.text
    ds = r.json()
    texts = await _section(ds, "hospital_course")
    assert texts == ["Afebrile from day 3; IV fluids stopped.", "Ambulant and tolerating diet."]
    await doctor.client.post(f"{API}/{ds['id']}/generate", headers={**doctor.headers, **_if(ds)})
    await drain()
    ds = (await doctor.client.get(f"{API}/{ds['id']}", headers=doctor.headers)).json()
    assert {"Afebrile from day 3; IV fluids stopped.", "Ambulant and tolerating diet."} <= set(
        await _section(ds, "hospital_course")
    )

    # Approval needs the discharge recorded on the admission
    blocked = await doctor.client.post(f"{API}/{ds['id']}/approve", headers={**doctor.headers, **_if(ds)})
    assert blocked.status_code == 409 and "Record the discharge" in blocked.json()["detail"]
    discharged = (ADMITTED + timedelta(days=3)).replace(microsecond=0)
    r = await doctor.client.post(
        f"/api/v1/encounters/{enc['id']}/discharge", headers=doctor.headers,
        json={"discharged_at": discharged.isoformat(), "discharge_condition": "Stable, afebrile"},
    )  # fmt: skip
    assert r.status_code == 200, r.text

    r = await doctor.client.post(f"{API}/{ds['id']}/approve", headers={**doctor.headers, **_if(ds)})
    assert r.status_code == 200, r.text
    ds = r.json()
    assert ds["status"] == "approved" and ds["pdf_document_id"]
    assert f"Discharged: {fmt(discharged, IST)}" in await _section(ds, "discharge_details")
    assert await _section(ds, "discharge_condition") == ["Stable, afebrile"]  # the record wins

    # Regression: a doctor's addition to the discharge condition survives the record rebuild
    amended = (await doctor.client.post(f"{API}/{ds['id']}/amend", headers=doctor.headers)).json()
    condition = amended["content"]["sections"]["discharge_condition"]["items"]
    r = await doctor.client.put(
        f"{API}/{amended['id']}",
        headers={**doctor.headers, **_if(amended)},
        json={"sections": {"discharge_condition": [*({"id": i["id"], "text": i["text"]} for i in condition),
                                                   {"text": "Ambulant without support"}]}},
    )  # fmt: skip
    assert r.status_code == 200, r.text
    assert await _section(r.json(), "discharge_condition") == ["Stable, afebrile", "Ambulant without support"]
    assert any("KMC-SYN-12345" in t for t in await _section(ds, "doctor_details"))
    pdf = await doctor.client.get(f"{API}/{ds['id']}/pdf", headers=doctor.headers)
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    edit = await doctor.client.put(
        f"{API}/{ds['id']}", headers={**doctor.headers, **_if(ds)}, json={"sections": {}}
    )
    assert edit.status_code == 409  # approved is immutable


async def test_discharge_is_tenant_isolated(doctor: Account, other_org_doctor: Account) -> None:
    p = await _patient(doctor)
    enc = await _admit(doctor, p["id"])
    ds = (await doctor.client.post(API, headers=doctor.headers, json={"encounter_id": enc["id"]})).json()
    assert (
        await other_org_doctor.client.get(f"{API}/{ds['id']}", headers=other_org_doctor.headers)
    ).status_code == 404
    r = await other_org_doctor.client.post(
        API, headers=other_org_doctor.headers, json={"encounter_id": enc["id"]}
    )
    assert r.status_code == 404


async def test_admission_validation(doctor: Account) -> None:
    p = await _patient(doctor)
    future = (datetime.now(UTC) + timedelta(days=2)).isoformat()
    r = await doctor.client.post("/api/v1/encounters", headers=doctor.headers,
                                 json={"patient_id": p["id"], "admitted_at": future})  # fmt: skip
    assert r.status_code == 400
    enc = await _admit(doctor, p["id"])
    before = (ADMITTED - timedelta(days=1)).isoformat()
    r = await doctor.client.post(f"/api/v1/encounters/{enc['id']}/discharge", headers=doctor.headers,
                                 json={"discharged_at": before, "discharge_condition": "Stable"})  # fmt: skip
    assert r.status_code == 400
