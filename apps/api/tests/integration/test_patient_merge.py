"""Phase 1 follow-up: merging duplicate patient records."""

from __future__ import annotations

from typing import Any

from sqlalchemy import text

from tests.conftest import Account, invite_and_activate, synthetic_patient

API = "/api/v1"


async def _patient(acct: Account, **kw: Any) -> dict[str, Any]:
    r = await acct.client.post(
        f"{API}/patients?confirm_not_duplicate=true", headers=acct.headers, json=synthetic_patient(**kw)
    )
    assert r.status_code == 201, r.text
    return dict(r.json())


async def test_merge_moves_everything_and_hides_the_duplicate(doctor: Account, owner_conn: Any) -> None:
    keep = await _patient(doctor)
    dup = await _patient(doctor)
    r = await doctor.client.post(
        f"{API}/patients/{dup['id']}/allergies",
        headers=doctor.headers,
        json={"substance_text": "Penicillin", "reaction": "rash", "severity": "moderate"},
    )
    assert r.status_code == 201, r.text
    c = await doctor.client.post(
        f"{API}/consultations",
        headers=doctor.headers,
        json={"patient_id": dup["id"], "doctor_language": "en", "patient_language": "en"},
    )
    assert c.status_code == 201, c.text
    rx = await doctor.client.post(
        f"{API}/prescriptions", headers=doctor.headers, json={"patient_id": dup["id"]}
    )
    assert rx.status_code == 201, rx.text

    r = await doctor.client.post(
        f"{API}/patients/{keep['id']}/merge",
        headers=doctor.headers,
        json={"duplicate_patient_id": dup["id"], "reason": "Registered twice at the front desk"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["moved"]["patient_allergies"] == 1
    assert body["moved"]["consultations"] == 1 and body["moved"]["prescriptions"] == 1
    assert body["moved"]["encounters"] == 1
    assert any(i["value"] == dup["mrn"] for i in body["patient"]["identifiers"])  # old MRN still findable

    # the kept record now carries the allergy, consultation and prescription
    allergies = (
        await doctor.client.get(f"{API}/patients/{keep['id']}/allergies", headers=doctor.headers)
    ).json()
    assert [a["substance_text"] for a in allergies] == ["Penicillin"]
    consults = await doctor.client.get(
        f"{API}/consultations", headers=doctor.headers, params={"patient_id": keep["id"]}
    )
    assert [x["id"] for x in consults.json()] == [c.json()["id"]]

    # the duplicate answers 410 with the kept id, is out of search, and is kept (not deleted or anonymized)
    gone = await doctor.client.get(f"{API}/patients/{dup['id']}", headers=doctor.headers)
    assert gone.status_code == 410 and gone.json()["extra"]["merged_into_patient_id"] == keep["id"]
    listed = (await doctor.client.get(f"{API}/patients", headers=doctor.headers)).json()["items"]
    assert dup["id"] not in {p["id"] for p in listed}
    row = (
        await owner_conn.execute(
            text("SELECT given_name, merged_into_patient_id, deleted_at FROM patients WHERE id = :i"),
            {"i": dup["id"]},
        )
    ).one()
    assert row.given_name == dup["given_name"] and str(row.merged_into_patient_id) == keep["id"]
    assert row.deleted_at is not None

    # both records got an audit entry; audit history of the duplicate is not rewritten
    actions = (
        await owner_conn.execute(
            text(
                "SELECT patient_id::text FROM audit_logs WHERE action = 'patient.merge' AND organization_id = :o"
            ),
            {"o": doctor.org_id},
        )
    ).scalars()
    assert set(actions) == {keep["id"], dup["id"]}
    old = (
        await owner_conn.execute(
            text("SELECT count(*) FROM audit_logs WHERE patient_id = :d AND action = 'patient.create'"),
            {"d": dup["id"]},
        )
    ).scalar_one()
    assert old == 1

    # merging again, or into the merged-away record, is refused
    again = await doctor.client.post(
        f"{API}/patients/{keep['id']}/merge",
        headers=doctor.headers,
        json={"duplicate_patient_id": dup["id"], "reason": "Registered twice at the front desk"},
    )
    assert again.status_code == 404


async def test_merge_needs_the_permission_and_stays_in_the_organization(
    doctor: Account, other_org_doctor: Account
) -> None:
    keep, dup = await _patient(doctor), await _patient(doctor)
    receptionist = await invite_and_activate(doctor, ["receptionist"])
    body = {"duplicate_patient_id": dup["id"], "reason": "Registered twice at the front desk"}
    r = await receptionist.client.post(
        f"{API}/patients/{keep['id']}/merge", headers=receptionist.headers, json=body
    )
    assert r.status_code == 403
    other = await _patient(other_org_doctor)
    r = await other_org_doctor.client.post(
        f"{API}/patients/{other['id']}/merge", headers=other_org_doctor.headers, json=body
    )
    assert r.status_code == 404  # another organization's duplicate id does not exist there
    same = await doctor.client.post(
        f"{API}/patients/{keep['id']}/merge",
        headers=doctor.headers,
        json={"duplicate_patient_id": keep["id"], "reason": "Same record twice"},
    )
    assert same.status_code == 400
