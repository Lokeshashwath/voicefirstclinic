"""Phase 6.2 follow-up: department filters on consultation and prescription lists."""

from __future__ import annotations

from typing import Any

from sqlalchemy import text

from tests.conftest import (
    STRONG_PASSWORD,
    Account,
    login,
    synthetic_patient,
    token_from_last_email,
    unique_email,
)

API = "/api/v1"


async def _work(acct: Account) -> tuple[str, str]:
    """A patient, a consultation and a prescription by ``acct``: returns (consultation id, prescription id)."""
    p = await acct.client.post(f"{API}/patients", headers=acct.headers, json=synthetic_patient())
    assert p.status_code == 201, p.text
    pid = p.json()["id"]
    c = await acct.client.post(
        f"{API}/consultations",
        headers=acct.headers,
        json={"patient_id": pid, "doctor_language": "en", "patient_language": "en"},
    )
    assert c.status_code == 201, c.text
    rx = await acct.client.post(f"{API}/prescriptions", headers=acct.headers, json={"patient_id": pid})
    assert rx.status_code == 201, rx.text
    return c.json()["id"], rx.json()["id"]


async def _ids(acct: Account, path: str, **params: Any) -> set[str]:
    r = await acct.client.get(f"{API}/{path}", headers=acct.headers, params=params)
    assert r.status_code == 200, r.text
    return {row["id"] for row in r.json()}


async def test_lists_filter_by_the_authors_department(
    doctor: Account, other_org_doctor: Account, owner_conn: Any
) -> None:
    r = await doctor.client.post(
        f"{API}/departments", headers=doctor.headers, json={"name": "Cardiology", "code": "CARD"}
    )
    assert r.status_code == 201, r.text
    card = r.json()["id"]
    email = unique_email("cardio")
    r = await doctor.client.post(
        f"{API}/users",
        headers=doctor.headers,
        json={
            "email": email,
            "full_name": "Synthetic Cardiologist",
            "roles": ["doctor"],
            "department_id": card,
        },
    )
    assert r.status_code == 201, r.text
    r = await doctor.client.post(
        f"{API}/auth/accept-invite", json={"token": token_from_last_email(email), "password": STRONG_PASSWORD}
    )
    assert r.status_code == 200, r.text
    cardiologist = await login(doctor.client, email)

    card_c, card_rx = await _work(cardiologist)
    other_c, other_rx = await _work(doctor)

    assert await _ids(doctor, "consultations", department_id=card) == {card_c}
    assert {card_c, other_c} <= await _ids(doctor, "consultations")
    assert await _ids(doctor, "prescriptions", department_id=card) == {card_rx}
    assert {card_rx, other_rx} <= await _ids(doctor, "prescriptions")

    # the encounter behind the consultation records the doctor's department
    dept = (
        await owner_conn.execute(
            text(
                "SELECT e.department_id FROM consultations c JOIN encounters e ON e.id = c.encounter_id "
                "WHERE c.id = :c"
            ),
            {"c": card_c},
        )
    ).scalar_one()
    assert str(dept) == card

    # another organization's department id filters to nothing, never to this organization's rows
    assert await _ids(other_org_doctor, "consultations", department_id=card) == set()
