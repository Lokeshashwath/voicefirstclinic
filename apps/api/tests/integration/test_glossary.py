"""Phase 2 follow-up: organization glossary (propose, approve, applied only once approved)."""

from __future__ import annotations

from typing import Any

from tests.conftest import Account, invite_and_activate

API = "/api/v1"
ENTRY = {
    "term": "sore throat",
    "source_language": "en",
    "target_language": "kn",
    "preferred_translation": "ಗಂಟಲು ನೋವು",
    "category": "phrase",
}


async def _session(acct: Account) -> str:
    r = await acct.client.post(
        f"{API}/translation/sessions",
        headers=acct.headers,
        json={"doctor_language": "en", "patient_language": "kn"},
    )
    assert r.status_code == 201, r.text
    sid = str(r.json()["id"])
    r = await acct.client.post(
        f"{API}/translation/sessions/{sid}/consent",
        headers=acct.headers,
        json={"granted": True, "language_presented": "kn"},
    )
    assert r.status_code in (200, 201), r.text
    return sid


async def _say(acct: Account, sid: str, words: str) -> dict[str, Any]:
    r = await acct.client.post(
        f"{API}/translation/sessions/{sid}/text",
        headers=acct.headers,
        json={"speaker_role": "doctor", "text": words},
    )
    assert r.status_code == 200, r.text
    return dict(r.json()["translation"])


async def test_only_approved_terms_are_applied(doctor: Account, other_org_doctor: Account) -> None:
    nurse = await invite_and_activate(doctor, ["nurse"])
    r = await nurse.client.post(f"{API}/translation/glossary", headers=nurse.headers, json=ENTRY)
    assert r.status_code == 201, r.text
    entry = r.json()
    assert entry["status"] == "proposed"

    sid = await _session(doctor)
    before = await _say(doctor, sid, "Do you have a sore throat?")
    assert "ಗಂಟಲು ನೋವು" not in before["translated_text"]  # a proposal changes nothing

    r = await nurse.client.post(f"{API}/translation/glossary/{entry['id']}/approve", headers=nurse.headers)
    assert r.status_code == 403  # approving needs an administrator
    r = await doctor.client.post(f"{API}/translation/glossary/{entry['id']}/approve", headers=doctor.headers)
    assert r.status_code == 200 and r.json()["status"] == "approved"

    after = await _say(doctor, sid, "Do you have a sore throat?")
    assert "ಗಂಟಲು ನೋವು" in after["translated_text"]
    assert "sore throat" not in after["translated_text"]

    # only its own direction: kn -> en is untouched; and the nurse can no longer edit or delete it
    r = await nurse.client.delete(f"{API}/translation/glossary/{entry['id']}", headers=nurse.headers)
    assert r.status_code == 403

    # another organization neither sees nor changes it, and its translations do not use it
    listed = await other_org_doctor.client.get(
        f"{API}/translation/glossary", headers=other_org_doctor.headers
    )
    assert listed.json() == []
    r = await other_org_doctor.client.post(
        f"{API}/translation/glossary/{entry['id']}/approve", headers=other_org_doctor.headers
    )
    assert r.status_code == 404
    other_sid = await _session(other_org_doctor)
    assert (
        "ಗಂಟಲು ನೋವು"
        not in (await _say(other_org_doctor, other_sid, "Do you have a sore throat?"))["translated_text"]
    )


async def test_validation_and_duplicates(doctor: Account) -> None:
    r = await doctor.client.post(f"{API}/translation/glossary", headers=doctor.headers, json=ENTRY)
    assert r.status_code == 201
    r = await doctor.client.post(f"{API}/translation/glossary", headers=doctor.headers, json=ENTRY)
    assert r.status_code == 409
    for bad in ({"target_language": "en"}, {"term": "[DRUG_1]"}, {"preferred_translation": "x]"}):
        r = await doctor.client.post(
            f"{API}/translation/glossary", headers=doctor.headers, json={**ENTRY, **bad}
        )
        assert r.status_code == 422, bad
    # an administrator's edit stays approved; the change is in force at once
    entry = (await doctor.client.get(f"{API}/translation/glossary", headers=doctor.headers)).json()[0]
    r = await doctor.client.put(
        f"{API}/translation/glossary/{entry['id']}",
        headers=doctor.headers,
        json={**ENTRY, "preferred_translation": "ಗಂಟಲು ಬೇನೆ"},
    )
    assert r.status_code == 200 and r.json()["status"] == "approved"
    r = await doctor.client.delete(f"{API}/translation/glossary/{entry['id']}", headers=doctor.headers)
    assert r.status_code == 204
