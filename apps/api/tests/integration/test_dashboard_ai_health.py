from __future__ import annotations

from typing import Any

from tests.conftest import Account, synthetic_patient

API = "/api/v1"


async def test_dashboard_counts_and_pending_widgets(doctor: Account) -> None:
    for _ in range(2):
        await doctor.client.post(f"{API}/patients", headers=doctor.headers, json=synthetic_patient())
    r = await doctor.client.get(f"{API}/dashboard/summary", headers=doctor.headers)
    assert r.status_code == 200
    widgets = {w["key"]: w for w in r.json()["widgets"]}
    assert widgets["total_patients"]["value"] == 2
    assert widgets["patients_today"]["value"] == 2
    assert widgets["consultations_today"]["available"] is True  # phase 3
    assert widgets["consultations_today"]["value"] == 0
    # Not-yet-built features never show fake numbers.
    # Phase 4: real counts (zero for a new clinic), no longer placeholders
    assert widgets["prescriptions_generated"]["available"] is True
    assert widgets["prescriptions_generated"]["value"] == 0
    assert (
        widgets["discharge_generated"]["available"] is True and widgets["discharge_generated"]["value"] == 0
    )


async def test_ai_capabilities_reports_mocks(doctor: Account) -> None:
    r = await doctor.client.get(f"{API}/ai/capabilities", headers=doctor.headers)
    assert r.status_code == 200
    body = r.json()
    assert body["any_mock"] is True
    assert "NOT REAL AI" in body["mock_notice"]
    caps = {c["capability"]: c for c in body["capabilities"]}
    assert set(caps) == {"asr", "langid", "mt", "tts", "llm", "extraction"}
    assert caps["llm"]["model"] == "claude-opus-5-5"
    assert caps["asr"]["default"]["is_mock"] is True


async def test_health_endpoints(client: Any) -> None:
    assert (await client.get(f"{API}/health/live")).json()["status"] == "ok"
    r = await client.get(f"{API}/health/ready")
    assert r.status_code == 200, r.text
    assert r.json()["checks"] == {"database": "ok", "migrations": "ok", "redis": "ok"}
