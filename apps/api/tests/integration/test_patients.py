from __future__ import annotations

from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import text

from tests.conftest import Account, synthetic_patient

API = "/api/v1/patients"


async def _create(acct: Account, **overrides: Any) -> dict[str, Any]:
    r = await acct.client.post(API, headers=acct.headers, json=synthetic_patient(**overrides))
    assert r.status_code == 201, r.text
    return r.json()


async def test_create_and_read_patient_with_encrypted_fields(doctor: Account, owner_conn: Any) -> None:
    p = await _create(doctor, phone="+91 98450 12345")
    assert p["mrn"].startswith("P") and len(p["mrn"]) == 7
    assert p["phone"] == "+91 98450 12345"
    assert p["address"]["city"] == "Mysuru"

    r = await doctor.client.get(f"{API}/{p['id']}", headers=doctor.headers)
    assert r.status_code == 200
    assert r.json()["emergency_contact"]["relation"] == "spouse"

    # Stored encrypted: the raw column must not contain the plaintext phone number.
    raw = (
        await owner_conn.execute(text("SELECT phone_enc FROM patients WHERE id = :i"), {"i": p["id"]})
    ).scalar_one()
    assert b"98450" not in bytes(raw)


async def test_mrn_is_sequential_per_org(doctor: Account) -> None:
    a = await _create(doctor)
    b = await _create(doctor)
    assert int(b["mrn"][1:]) == int(a["mrn"][1:]) + 1


async def test_age_only_patient(doctor: Account) -> None:
    data = synthetic_patient()
    del data["date_of_birth"]
    data["age_years"] = 45
    r = await doctor.client.post(API, headers=doctor.headers, json=data)
    assert r.status_code == 201
    assert r.json()["age_years"] == 45 and r.json()["age_is_estimated"] is True


async def test_validation_rejects_future_dob_and_aadhaar(doctor: Account) -> None:
    r = await doctor.client.post(
        API, headers=doctor.headers, json=synthetic_patient(date_of_birth="2999-01-01")
    )
    assert r.status_code == 422
    r = await doctor.client.post(
        API,
        headers=doctor.headers,
        json=synthetic_patient(identifiers=[{"system": "other", "value": "1234 5678 9012"}]),
    )
    assert r.status_code == 422
    assert "Aadhaar" in r.text


async def test_search_by_name_mrn_and_phone(doctor: Account) -> None:
    p = await _create(doctor, given_name="Shwetha", family_name="Gowda", phone="+91 99001 22334")
    for q in ("shwetha", "Gowda", p["mrn"], "9900122334"):
        r = await doctor.client.get(API, headers=doctor.headers, params={"q": q})
        assert r.status_code == 200
        assert p["id"] in [i["id"] for i in r.json()["items"]], q
    item = next(i for i in r.json()["items"] if i["id"] == p["id"])
    assert item["phone_last4"] == "2334"


async def test_cursor_pagination(doctor: Account) -> None:
    ids = {(await _create(doctor))["id"] for _ in range(5)}
    seen: list[str] = []
    cursor = None
    while True:
        params: dict[str, Any] = {"limit": 2}
        if cursor:
            params["cursor"] = cursor
        r = await doctor.client.get(API, headers=doctor.headers, params=params)
        body = r.json()
        seen += [i["id"] for i in body["items"]]
        cursor = body["next_cursor"]
        if not cursor:
            break
    assert ids <= set(seen)
    assert len(seen) == len(set(seen))


async def test_duplicate_detection_blocks_then_allows_override(doctor: Account) -> None:
    original = await _create(
        doctor,
        given_name="Ramesh",
        family_name="Kumar",
        date_of_birth="1970-05-10",
        phone="+91 98860 11111",
        gender="male",
    )
    dup = synthetic_patient(
        given_name="Ramesh",
        family_name="Kumar",
        date_of_birth="1970-05-10",
        phone="098860 11111",
        gender="male",
    )
    r = await doctor.client.post(API, headers=doctor.headers, json=dup)
    assert r.status_code == 409
    body = r.json()
    assert body["code"] == "possible_duplicate"
    assert body["extra"]["candidates"][0]["id"] == original["id"]
    assert "same phone number" in body["extra"]["candidates"][0]["reasons"]

    r = await doctor.client.post(
        API, headers=doctor.headers, json=dup, params={"confirm_not_duplicate": "true"}
    )
    assert r.status_code == 201

    r = await doctor.client.post(
        f"{API}/duplicates/check",
        headers=doctor.headers,
        json={"given_name": "Ramesh", "family_name": "Kumar", "date_of_birth": "1970-05-10"},
    )
    assert r.json()["is_likely_duplicate"] is True


async def test_different_person_not_flagged(doctor: Account) -> None:
    await _create(doctor, given_name="Lakshmi", family_name="Rao", date_of_birth="1985-01-01")
    r = await doctor.client.post(
        f"{API}/duplicates/check",
        headers=doctor.headers,
        json={"given_name": "Venkatesh", "family_name": "Murthy", "date_of_birth": "1990-03-03"},
    )
    assert r.json()["is_likely_duplicate"] is False


async def test_update_patient(doctor: Account) -> None:
    p = await _create(doctor)
    data = synthetic_patient(given_name="Updated", preferred_language="hi")
    r = await doctor.client.put(f"{API}/{p['id']}", headers=doctor.headers, json=data)
    assert r.status_code == 200
    assert r.json()["given_name"] == "Updated" and r.json()["preferred_language"] == "hi"


async def test_allergy_condition_medication_crud_and_timeline(doctor: Account) -> None:
    p = await _create(doctor)
    base = f"{API}/{p['id']}"
    r = await doctor.client.post(
        f"{base}/allergies",
        headers=doctor.headers,
        json={"substance_text": "Penicillin", "severity": "severe", "reaction": "Rash"},
    )
    assert r.status_code == 201
    allergy = r.json()
    assert allergy["source"] == "patient_reported"
    r = await doctor.client.put(
        f"{base}/allergies/{allergy['id']}",
        headers=doctor.headers,
        json={
            "substance_text": "Penicillin",
            "severity": "severe",
            "verification_status": "confirmed",
            "source": "clinician",
        },
    )
    assert r.json()["verification_status"] == "confirmed"

    assert (
        await doctor.client.post(
            f"{base}/conditions",
            headers=doctor.headers,
            json={"display_text": "Type 2 diabetes mellitus", "code": "E11", "code_system": "icd10"},
        )
    ).status_code == 201
    med = (
        await doctor.client.post(
            f"{base}/medications",
            headers=doctor.headers,
            json={"name_text": "Metformin", "dose_text": "500 mg", "frequency_text": "BD"},
        )
    ).json()

    r = await doctor.client.delete(f"{base}/medications/{med['id']}", headers=doctor.headers)
    assert r.status_code == 204
    meds = (await doctor.client.get(f"{base}/medications", headers=doctor.headers)).json()
    assert meds == []

    timeline = (await doctor.client.get(f"{base}/timeline", headers=doctor.headers)).json()
    types = [e["type"] for e in timeline]
    assert "allergy_recorded" in types and "condition_recorded" in types and types[-1] == "patient_registered"
    assert "medication_recorded" not in types  # deleted


async def test_access_history_records_reads(doctor: Account) -> None:
    p = await _create(doctor)
    await doctor.client.get(f"{API}/{p['id']}", headers=doctor.headers)
    r = await doctor.client.get(f"{API}/{p['id']}/access-history", headers=doctor.headers)
    assert r.status_code == 200
    actions = [e["action"] for e in r.json()]
    assert "patient.read" in actions and "patient.create" in actions
    assert r.json()[0]["actor_name"]


async def test_unknown_patient_is_404(doctor: Account) -> None:
    r = await doctor.client.get(f"{API}/00000000-0000-7000-8000-000000000000", headers=doctor.headers)
    assert r.status_code == 404
    assert r.json()["code"] == "not_found"


async def test_requires_authentication(client: AsyncClient) -> None:
    r = await client.get(API)
    assert r.status_code == 401


async def test_write_is_committed_before_the_response_is_sent(
    doctor: Account, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A client must never get a success response for a write that did not commit.

    Regression: with FastAPI's default dependency scope the session committed after the response was
    sent, so a failed commit still returned 201 and a fast follow-up read could see stale data.
    """
    from httpx import ASGITransport, AsyncClient
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.main import app

    async def failing_commit(self: AsyncSession) -> None:
        raise RuntimeError("simulated commit failure")

    monkeypatch.setattr(AsyncSession, "commit", failing_commit)
    # Return the real HTTP response instead of re-raising, to see what the client was told.
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(
        transport=transport, base_url="http://testserver", cookies=doctor.client.cookies
    ) as c:
        r = await c.post(API, headers=doctor.headers, json={"given_name": "Asha", "family_name": "Rao"})
    assert r.status_code == 500, f"a write that failed to commit reported {r.status_code}"
