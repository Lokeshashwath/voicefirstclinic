"""Workflow A building blocks over REST: standalone translation with no patient and no EHR."""

from __future__ import annotations

import io
import json
import wave
from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import text

import app.ai.service as ai_service
from app.ai.registry import RoutingConfig
from tests.ai_validation.sarvam_fake import FakeSarvam, fake_sarvam
from tests.conftest import Account

API = "/api/v1/translation"


def _wav(seconds: float = 1.0) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\x01\x00" * int(16000 * seconds))
    return buf.getvalue()


async def _session(acct: Account, **body: Any) -> dict[str, Any]:
    r = await acct.client.post(f"{API}/sessions", headers=acct.headers, json=body)
    assert r.status_code == 201, r.text
    return r.json()


async def _consent(acct: Account, sid: str, granted: bool = True) -> dict[str, Any]:
    r = await acct.client.post(
        f"{API}/sessions/{sid}/consent",
        headers=acct.headers,
        json={"granted": granted, "language_presented": "kn", "method": "verbal_witnessed"},
    )
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture
def sarvam_routing(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeSarvam]:
    """Route ASR/LID/MT/TTS to the real Sarvam adapter, talking to the documented-shape fake."""
    config = RoutingConfig.from_env({f"AI_{c}_PROVIDER": "sarvam" for c in ("ASR", "LANGID", "MT", "TTS")})
    monkeypatch.setattr(ai_service, "get_routing", lambda: config)
    with fake_sarvam() as fake:
        yield fake


async def test_session_needs_no_patient_and_requires_consent(doctor: Account) -> None:
    s = await _session(doctor, doctor_language="en", patient_language=None)
    assert s["patient_id"] is None and s["auto_detect"] is True
    assert set(s["consent_missing"]) == {"audio_recording", "ai_processing"}
    r = await doctor.client.post(
        f"{API}/sessions/{s['id']}/text",
        headers=doctor.headers,
        json={"speaker_role": "patient", "text": "ನನಗೆ ಜ್ವರ ಇದೆ"},
    )
    assert r.status_code == 409
    assert r.json()["code"] == "consent_required"

    refused = await _consent(doctor, s["id"], granted=False)
    assert refused["consent_missing"]  # a refusal does not unlock recording
    granted = await _consent(doctor, s["id"])
    assert granted["consent_missing"] == []


async def test_two_way_text_turns_with_auto_detect(doctor: Account) -> None:
    s = await _session(doctor, doctor_language="en")
    await _consent(doctor, s["id"])

    # Doctor cannot speak first when the patient's language is unknown
    r = await doctor.client.post(
        f"{API}/sessions/{s['id']}/text",
        headers=doctor.headers,
        json={"speaker_role": "doctor", "text": "How many days?"},
    )
    assert r.status_code == 400

    r = await doctor.client.post(
        f"{API}/sessions/{s['id']}/text",
        headers=doctor.headers,
        json={"speaker_role": "patient", "text": "ನನಗೆ ಜ್ವರ ಇದೆ"},
    )
    assert r.status_code == 200, r.text
    turn = r.json()
    assert turn["transcript"]["language"] == "kn"
    assert turn["translation"]["target_language"] == "en"
    assert turn["translation"]["translated_text"] == "I have a fever"  # mock phrase table
    assert turn["translation"]["is_mock"] is True
    assert turn["audio_url"].endswith("/audio")

    r = await doctor.client.post(
        f"{API}/sessions/{s['id']}/text",
        headers=doctor.headers,
        json={"speaker_role": "doctor", "text": "How many days?"},
    )
    reply = r.json()
    assert reply["transcript"]["language"] == "en"
    assert reply["translation"]["target_language"] == "kn"  # learned from the patient's turn
    assert reply["translation"]["translated_text"] == "ಎಷ್ಟು ದಿನಗಳಿಂದ?"

    history = (await doctor.client.get(f"{API}/sessions/{s['id']}/transcript", headers=doctor.headers)).json()
    assert [t["transcript"]["sequence"] for t in history] == [1, 2]
    assert [t["transcript"]["speaker_role"] for t in history] == ["patient", "doctor"]


async def test_voice_upload_turn_with_sarvam(doctor: Account, sarvam_routing: FakeSarvam) -> None:
    s = await _session(doctor, doctor_language="en")
    await _consent(doctor, s["id"])
    sarvam_routing.translations = {
        "ನನಗೆ ಮೂರು ದಿನದಿಂದ ಜ್ವರ ಇದೆ": "I have had fever for three days",
        "I have had fever for three days": "ನನಗೆ ಮೂರು ದಿನದಿಂದ ಜ್ವರ ಇದೆ",
    }
    r = await doctor.client.post(
        f"{API}/sessions/{s['id']}/process",
        headers=doctor.headers,
        data={"speaker_role": "patient"},
        files={"file": ("turn.wav", _wav(), "audio/wav")},
    )
    assert r.status_code == 200, r.text
    turn = r.json()
    assert turn["transcript"]["provider"] == "sarvam" and turn["transcript"]["is_mock"] is False
    assert turn["transcript"]["language"] == "kn"
    assert turn["transcript"]["language_confidence"] == pytest.approx(0.93)
    assert turn["transcript"]["duration_ms"] == 1000
    assert turn["translation"]["translated_text"] == "I have had fever for three days"
    assert turn["translation"]["confidence_band"] == "high"  # back-translation matches the source
    paths = [req.url.path for req in sarvam_routing.requests]
    # recognition, translation, then the meaning check (back-translation) and the voice side by side
    assert paths[:2] == ["/speech-to-text", "/translate"]
    assert sorted(paths[2:]) == ["/text-to-speech", "/translate"]

    audio = await doctor.client.get(turn["audio_url"], headers=doctor.headers)
    assert audio.status_code == 200 and audio.headers["content-type"] == "audio/mpeg"
    assert audio.content.startswith(b"ID3")


async def test_dose_mismatch_is_flagged_low(doctor: Account, sarvam_routing: FakeSarvam) -> None:
    s = await _session(doctor, doctor_language="en", patient_language="kn")
    await _consent(doctor, s["id"])
    source = "Take Paracetamol 650 mg twice daily for 3 days"
    # Medicine names reach the translator as placeholders and come back in their original spelling.
    masked = "Take [DRUG_1] 650 mg twice daily for 3 days"
    sarvam_routing.translations = {masked: "[DRUG_1] 65 mg ದಿನಕ್ಕೆ ಎರಡು ಬಾರಿ 3 ದಿನ ತೆಗೆದುಕೊಳ್ಳಿ"}
    r = await doctor.client.post(
        f"{API}/sessions/{s['id']}/text",
        headers=doctor.headers,
        json={"speaker_role": "doctor", "text": source},
    )
    tr = r.json()["translation"]
    codes = {w["code"]: w for w in tr["warnings"]}
    assert tr["confidence_band"] == "low"
    assert "missing 650" in codes["numeric_mismatch"]["detail"]
    assert codes["numeric_mismatch"]["severity"] == "high"
    assert {"kind": "drug", "text": "Paracetamol"} in tr["protected_terms"]
    assert tr["translated_text"].startswith("Paracetamol 65 mg")
    assert "drug_name_unverified" not in codes


async def test_provider_outage_is_a_clear_503(doctor: Account, sarvam_routing: FakeSarvam) -> None:
    s = await _session(doctor, doctor_language="en", patient_language="kn")
    await _consent(doctor, s["id"])
    sarvam_routing.fail_with = (503, {"error": {"code": "model_call_error", "message": "x"}})
    r = await doctor.client.post(
        f"{API}/sessions/{s['id']}/text",
        headers=doctor.headers,
        json={"speaker_role": "doctor", "text": "Any cough?"},
    )
    assert r.status_code == 503
    assert r.json()["code"] == "provider_unavailable"


async def test_corrections_keep_originals_and_refresh_audio(doctor: Account, owner_conn: Any) -> None:
    s = await _session(doctor, doctor_language="en", patient_language="kn")
    await _consent(doctor, s["id"])
    turn = (
        await doctor.client.post(
            f"{API}/sessions/{s['id']}/text",
            headers=doctor.headers,
            json={"speaker_role": "doctor", "text": "Any cough?"},
        )
    ).json()
    tid, trid = turn["transcript"]["id"], turn["translation"]["id"]
    first_audio = (await doctor.client.get(turn["audio_url"], headers=doctor.headers)).content

    r = await doctor.client.patch(
        f"{API}/translations/{trid}", headers=doctor.headers, json={"corrected_text": "ನಿಮಗೆ ಕೆಮ್ಮು ಇದೆಯೇ?"}
    )
    assert r.json()["corrected_text"] == "ನಿಮಗೆ ಕೆಮ್ಮು ಇದೆಯೇ?"
    assert r.json()["translated_text"] == "ಕೆಮ್ಮು ಇದೆಯಾ?"  # machine output is never overwritten
    new_audio = (await doctor.client.get(turn["audio_url"], headers=doctor.headers)).content
    assert new_audio != first_audio  # spoken output re-generated from the corrected text

    r = await doctor.client.patch(
        f"{API}/transcripts/{tid}", headers=doctor.headers, json={"corrected_text": "Any cough or cold?"}
    )
    assert r.json()["text"] == "Any cough?" and r.json()["corrected_text"] == "Any cough or cold?"
    stored = (
        await owner_conn.execute(text("SELECT text FROM transcripts WHERE id = :i"), {"i": tid})
    ).scalar_one()
    assert stored == "Any cough?"


async def test_tts_audio_is_encrypted_at_rest(doctor: Account) -> None:
    from app.core.redis import get_redis

    s = await _session(doctor, doctor_language="en", patient_language="kn")
    await _consent(doctor, s["id"])
    turn = (
        await doctor.client.post(
            f"{API}/sessions/{s['id']}/text",
            headers=doctor.headers,
            json={"speaker_role": "doctor", "text": "Any cough?"},
        )
    ).json()
    keys = [k async for k in get_redis().scan_iter(match=f"tts:*:{turn['translation']['id']}")]
    assert len(keys) == 1
    blob = bytes.fromhex(await get_redis().get(keys[0]))
    assert b"RIFF" not in blob and b"WAVE" not in blob  # mock TTS returns WAV; stored ciphertext only
    assert 0 < await get_redis().ttl(keys[0]) <= 24 * 3600


async def test_pause_resume_end(doctor: Account) -> None:
    s = await _session(doctor, doctor_language="en", patient_language="hi")
    await _consent(doctor, s["id"])
    assert (await doctor.client.post(f"{API}/sessions/{s['id']}/pause", headers=doctor.headers)).json()[
        "status"
    ] == "paused"
    r = await doctor.client.post(
        f"{API}/sessions/{s['id']}/text",
        headers=doctor.headers,
        json={"speaker_role": "doctor", "text": "Hello"},
    )
    assert r.status_code == 409
    await doctor.client.post(f"{API}/sessions/{s['id']}/resume", headers=doctor.headers)
    assert (await doctor.client.post(f"{API}/sessions/{s['id']}/end", headers=doctor.headers)).json()[
        "status"
    ] == "ended"
    assert (
        await doctor.client.post(f"{API}/sessions/{s['id']}/resume", headers=doctor.headers)
    ).status_code == 409


async def test_translation_is_tenant_isolated(doctor: Account, other_org_doctor: Account) -> None:
    s = await _session(doctor, doctor_language="en", patient_language="kn")
    await _consent(doctor, s["id"])
    turn = (
        await doctor.client.post(
            f"{API}/sessions/{s['id']}/text",
            headers=doctor.headers,
            json={"speaker_role": "doctor", "text": "Any cough?"},
        )
    ).json()
    b = other_org_doctor
    for method, path in [
        ("GET", f"/sessions/{s['id']}"),
        ("GET", f"/sessions/{s['id']}/transcript"),
        ("POST", f"/sessions/{s['id']}/ws-ticket"),
        ("GET", f"/translations/{turn['translation']['id']}/audio"),
    ]:
        r = await b.client.request(method, f"{API}{path}", headers=b.headers)
        assert r.status_code == 404, path
    r = await b.client.patch(
        f"{API}/translations/{turn['translation']['id']}",
        headers=b.headers,
        json={"corrected_text": "tampered"},
    )
    assert r.status_code == 404


async def test_languages_and_consent_notice(doctor: Account) -> None:
    langs = (await doctor.client.get(f"{API}/languages", headers=doctor.headers)).json()
    from app.core.languages import LANGUAGE_CODES

    assert {lang["code"] for lang in langs} == set(LANGUAGE_CODES)
    urdu = next(lang for lang in langs if lang["code"] == "ur")
    assert urdu["voice"] is False and urdu["tts"] is None and urdu["rtl"] is True
    odia = next(lang for lang in langs if lang["code"] == "or")
    assert odia["name"] == "Odia" and odia["native_name"] == "ଓଡ଼ିଆ"
    notices = {
        n["language"]: n
        for n in (await doctor.client.get(f"{API}/consent-notice", headers=doctor.headers)).json()
    }
    assert notices["en"]["reviewed"] is True
    assert notices["kn"]["reviewed"] is False  # draft translation, flagged until reviewed
    assert all(n["reviewed"] is False for code, n in notices.items() if code != "en")


async def test_receptionist_cannot_use_translator(doctor: Account) -> None:
    from tests.conftest import invite_and_activate

    rec = await invite_and_activate(doctor, ["receptionist"])
    r = await rec.client.post(f"{API}/sessions", headers=rec.headers, json={"doctor_language": "en"})
    assert r.status_code == 403


async def test_text_only_language_gets_text_and_no_audio(doctor: Account) -> None:
    s = await _session(doctor, doctor_language="en", patient_language="ur")
    await _consent(doctor, s["id"])
    r = await doctor.client.post(
        f"{API}/sessions/{s['id']}/text",
        headers=doctor.headers,
        json={"speaker_role": "doctor", "text": "Any cough?"},
    )
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["text_only"] is True
    assert out["audio_url"] is None and out["tts_error"] is None
    assert out["translation"]["target_language"] == "ur"
    audio = await doctor.client.get(
        f"{API}/translations/{out['translation']['id']}/audio", headers=doctor.headers
    )
    assert audio.status_code == 404
    assert "Urdu" in audio.json()["detail"]


async def test_recogniser_is_told_the_patients_medicines_and_allergies_first(
    doctor: Account, sarvam_routing: FakeSarvam
) -> None:
    """Hints for this conversation: the patient's record first, then common medicines; and a misheard medicine
    name in the transcript is flagged for the doctor, never changed."""
    from tests.conftest import synthetic_patient

    r = await doctor.client.post(
        "/api/v1/patients?confirm_not_duplicate=true", headers=doctor.headers, json=synthetic_patient()
    )
    pid = r.json()["id"]
    for path, body in (
        ("allergies", {"substance_text": "Penicillin", "reaction": "rash", "severity": "moderate"}),
        ("medications", {"name_text": "Warfarin", "dose_text": "5 mg"}),
    ):
        r = await doctor.client.post(f"/api/v1/patients/{pid}/{path}", headers=doctor.headers, json=body)
        assert r.status_code == 201, r.text
    s = await _session(doctor, doctor_language="en", patient_language="kn", patient_id=pid)
    await _consent(doctor, s["id"])
    sarvam_routing.transcript = "Use the Salbutal inhaler"
    sarvam_routing.detected_language = "en-IN"
    r = await doctor.client.post(
        f"{API}/sessions/{s['id']}/process",
        headers=doctor.headers,
        data={"speaker_role": "doctor"},
        files={"file": ("turn.wav", _wav(), "audio/wav")},
    )
    assert r.status_code == 200, r.text
    body = sarvam_routing.requests[0].content.decode("utf-8", "replace")
    keyterms = json.loads(body.split('name="keyterms"\r\n\r\n', 1)[1].split("\r\n", 1)[0])
    assert keyterms[:2] == ["Warfarin", "Penicillin"] and "Salbutamol" in keyterms and len(keyterms) == 50
    assert r.json()["transcript"]["text"] == "Use the Salbutal inhaler"  # as heard
    assert r.json()["transcript"]["medicine_checks"] == [{"heard": "Salbutal", "known": "Salbutamol"}]
