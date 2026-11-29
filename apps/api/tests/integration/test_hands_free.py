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


async def test_hands_free_needs_two_known_different_languages(doctor: Account) -> None:
    unknown = await _session(doctor, None)
    r = await _auto(doctor, unknown, "Hello")
    assert r.status_code == 400 and "Hands-free" in r.json()["detail"]
    same = await _session(doctor, "en")
    r = await _auto(doctor, same, "Hello")
    assert r.status_code == 400 and "Hands-free" in r.json()["detail"]
