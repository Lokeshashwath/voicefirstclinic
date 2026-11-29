"""DEMO_SKIP_CONSENT: demonstrations with synthetic patients record without the consent step, and say so."""

from __future__ import annotations

from typing import Any

import pytest

from app.core.config import get_settings
from tests.conftest import Account, synthetic_patient

API = "/api/v1"


@pytest.fixture
def demo_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "demo_skip_consent", True)


async def _consultation(acct: Account) -> dict[str, Any]:
    r = await acct.client.post(
        f"{API}/patients?confirm_not_duplicate=true", headers=acct.headers, json=synthetic_patient()
    )
    r = await acct.client.post(
        f"{API}/consultations",
        headers=acct.headers,
        json={"patient_id": r.json()["id"], "doctor_language": "en", "patient_language": "en"},
    )
    assert r.status_code == 201, r.text
    return dict(r.json())


async def test_demo_mode_records_without_the_consent_step(doctor: Account, demo_mode: None) -> None:
    c = await _consultation(doctor)
    assert c["consent_missing"] == []
    r = await doctor.client.post(f"{API}/consultations/{c['id']}/start", headers=doctor.headers)
    assert r.status_code == 200, r.text
    r = await doctor.client.post(
        f"{API}/translation/sessions/{c['translation_session_id']}/text",
        headers=doctor.headers,
        json={"speaker_role": "patient", "text": "I have had fever for three days"},
    )
    assert r.status_code == 200, r.text
    caps = (await doctor.client.get(f"{API}/ai/capabilities", headers=doctor.headers)).json()
    assert caps["demo_notice"].startswith("DEMO MODE")  # shown in the app's banner


async def test_without_demo_mode_consent_is_still_required(doctor: Account) -> None:
    c = await _consultation(doctor)
    assert set(c["consent_missing"]) == {"audio_recording", "ai_processing"}
    r = await doctor.client.post(f"{API}/consultations/{c['id']}/start", headers=doctor.headers)
    assert r.status_code == 409 and r.json()["code"] == "consent_required"
    caps = (await doctor.client.get(f"{API}/ai/capabilities", headers=doctor.headers)).json()
    assert caps["demo_notice"] is None
