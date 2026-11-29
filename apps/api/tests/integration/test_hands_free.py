"""Phase 2 follow-up: hands-free turns infer the speaker from the detected language, and never guess."""

from __future__ import annotations

from typing import Any

from tests.conftest import Account

API = "/api/v1"


async def _session(acct: Account, patient_language: str | None) -> str:
    body: dict[str, Any] = {"doctor_language": "en"}
    if patient_language:
        body["patient_language"] = patient_language
    r = await acct.client.post(f"{API}/translation/sessions", headers=acct.headers, json=body)
    assert r.status_code == 201, r.text
    sid = str(r.json()["id"])
    await acct.client.post(
        f"{API}/translation/sessions/{sid}/consent",
        headers=acct.headers,
        json={"granted": True, "language_presented": patient_language or "en"},
    )
    return sid


async def _auto(acct: Account, sid: str, words: str) -> Any:
    return await acct.client.post(
        f"{API}/translation/sessions/{sid}/text",
        headers=acct.headers,
        json={"speaker_role": "auto", "text": words},
    )


async def test_speaker_follows_the_language(doctor: Account) -> None:
    sid = await _session(doctor, "kn")
    r = await _auto(doctor, sid, "ನನಗೆ ಜ್ವರ ಇದೆ")
    assert r.status_code == 200, r.text
    t = r.json()["transcript"]
    assert (t["speaker_role"], t["speaker_attribution"], t["language"]) == ("patient", "language", "kn")
    assert r.json()["translation"]["target_language"] == "en"

    r = await _auto(doctor, sid, "How many days?")
    assert r.status_code == 200, r.text
    t = r.json()["transcript"]
    assert (t["speaker_role"], t["speaker_attribution"]) == ("doctor", "language")
    assert r.json()["translation"]["translated_text"] == "ಎಷ್ಟು ದಿನಗಳಿಂದ?"

    # a third language matches neither side: refused, nothing stored
    r = await _auto(doctor, sid, "मुझे बुखार है")
    assert r.status_code == 400 and "neither" in r.json()["detail"]
    transcript = (
        await doctor.client.get(f"{API}/translation/sessions/{sid}/transcript", headers=doctor.headers)
    ).json()
    assert len(transcript["turns"] if isinstance(transcript, dict) else transcript) == 2

    # buttons still work and are recorded as selected
    r = await doctor.client.post(
        f"{API}/translation/sessions/{sid}/text",
        headers=doctor.headers,
        json={"speaker_role": "doctor", "text": "Any cough?"},
    )
    assert r.json()["transcript"]["speaker_attribution"] == "selected"


async def test_hands_free_with_auto_detect(doctor: Account) -> None:
    """Auto-detect: the doctor's language is the doctor, any other clearly detected language is the patient."""
    sid = await _session(doctor, None)
    # the patient's language is not known yet, so a doctor turn has nothing to aim at
    r = await _auto(doctor, sid, "How many days?")
    assert r.status_code == 400 and "not known yet" in r.json()["detail"]

    r = await _auto(doctor, sid, "ನನಗೆ ಜ್ವರ ಇದೆ")
    assert r.status_code == 200, r.text
    t = r.json()["transcript"]
    assert (t["speaker_role"], t["speaker_attribution"], t["language"]) == ("patient", "language", "kn")
    assert r.json()["translation"]["translated_text"] == "I have a fever"

    r = await _auto(doctor, sid, "How many days?")  # replies go to the patient's detected language
    assert r.status_code == 200, r.text
    assert r.json()["transcript"]["speaker_role"] == "doctor"
    assert r.json()["translation"]["target_language"] == "kn"

    r = await _auto(doctor, sid, "मुझे बुखार है")  # the patient may switch language: still the patient
    assert r.status_code == 200, r.text
    assert (r.json()["transcript"]["speaker_role"], r.json()["transcript"]["language"]) == ("patient", "hi")


async def test_hands_free_refuses_same_language(doctor: Account) -> None:
    same = await _session(doctor, "en")
    r = await _auto(doctor, same, "Hello")
    assert r.status_code == 400 and "Hands-free" in r.json()["detail"]
