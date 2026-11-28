"""Phase 6.1: plans, subscriptions, entitlements and usage. Prices are data; nothing is invented."""

from __future__ import annotations

import io
import uuid
import wave
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from app.core.security import hash_password
from tests.conftest import STRONG_PASSWORD, Account, login, unique_email
from tests.integration.test_ehr_integration import owner_exec
from tests.integration.test_history import _signed_rx
from tests.integration.test_prescriptions import _patient, _ready_to_sign


@pytest.fixture
async def platform(app: Any) -> Any:
    """A platform super admin (no organization), created as the platform's operators would via the CLI."""
    email = unique_email("ops")
    uid = uuid.uuid4()
    await owner_exec(
        "INSERT INTO users (id, organization_id, email, password_hash, full_name, status, preferred_language,"
        " created_at, updated_at) VALUES (:id, NULL, :e, :p, 'Platform Operator', 'active', 'en', now(), now())",
        id=uid,
        e=email,
        p=hash_password(STRONG_PASSWORD),
    )
    await owner_exec(
        "INSERT INTO user_roles (id, user_id, role_id, organization_id) "
        "SELECT gen_random_uuid(), :id, r.id, NULL FROM roles r WHERE r.key = 'super_admin' AND r.organization_id IS NULL",
        id=uid,
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as c:
        yield await login(c, email)


async def _set_plan(ops: Account, org_id: str, plan: str, **kw: Any) -> dict[str, Any]:
    r = await ops.client.put(
        f"/api/v1/admin/organizations/{org_id}/subscription",
        headers=ops.headers,
        json={"plan_key": plan, **kw},
    )
    assert r.status_code == 200, r.text
    return dict(r.json())


def _wav(seconds: float = 1.0) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\x00\x00" * int(16000 * seconds))
    return buf.getvalue()


async def test_plans_are_data_and_only_super_admins_edit_them(doctor: Account, platform: Account) -> None:
    ent = (await doctor.client.get("/api/v1/billing/entitlements", headers=doctor.headers)).json()
    assert ent["plan_key"] == "enterprise" and ent["status"] == "trialing" and all(ent["features"].values())
    plans = (await doctor.client.get("/api/v1/billing/plans", headers=doctor.headers)).json()
    assert [p["key"] for p in plans] == ["individual", "clinic", "hospital", "enterprise"]
    assert all(p["price_amount"] is None for p in plans)  # no price is invented
    assert (await doctor.client.get("/api/v1/admin/plans", headers=doctor.headers)).status_code == 403
    assert (
        await doctor.client.put(
            f"/api/v1/admin/organizations/{doctor.org_id}/subscription",
            headers=doctor.headers,
            json={"plan_key": "individual"},
        )
    ).status_code == 403

    await _set_plan(platform, doctor.org_id, "clinic", status="active")
    preview = (
        await platform.client.get(
            f"/api/v1/admin/organizations/{doctor.org_id}/invoice-preview", headers=platform.headers
        )
    ).json()
    assert preview["total"] is None and "No price is set" in preview["note"]
    clinic = next(
        p
        for p in (await platform.client.get("/api/v1/admin/plans", headers=platform.headers)).json()
        if p["key"] == "clinic"
    )
    r = await platform.client.patch(
        f"/api/v1/admin/plans/{clinic['id']}", headers=platform.headers, json={"price_amount": "4999.00"}
    )
    assert r.status_code == 200 and r.json()["price_amount"] == "4999.00"
    preview = (
        await platform.client.get(
            f"/api/v1/admin/organizations/{doctor.org_id}/invoice-preview", headers=platform.headers
        )
    ).json()
    assert preview["total"] == "4999.00" and preview["provider"] == "manual" and "GST" in preview["note"]
    bad = await platform.client.patch(
        f"/api/v1/admin/plans/{clinic['id']}", headers=platform.headers, json={"features": ["teleport"]}
    )
    assert bad.status_code == 400
    await platform.client.patch(
        f"/api/v1/admin/plans/{clinic['id']}", headers=platform.headers, json={"price_amount": None}
    )
    orgs = (await platform.client.get("/api/v1/admin/organizations", headers=platform.headers)).json()
    assert any(o["id"] == doctor.org_id and o["plan_key"] == "clinic" for o in orgs)


async def test_features_follow_the_plan(doctor: Account, platform: Account) -> None:
    await doctor.client.put(
        "/api/v1/organizations/current", headers=doctor.headers, json={"operating_mode": "integrated"}
    )
    await _set_plan(platform, doctor.org_id, "clinic", status="active")
    r = await doctor.client.post(
        "/api/v1/integrations/connections",
        headers=doctor.headers,
        json={"name": "Hospital EHR", "connector_type": "fhir_r4", "base_url": "http://fhir.test"},
    )
    assert r.status_code == 403 and r.json()["code"] == "plan_required" and "Clinic" in r.json()["detail"]
    patient = await _patient(doctor)
    admit = {
        "patient_id": patient["id"],
        "admitted_at": "2026-11-20T09:00:00+05:30",
        "admission_reason": "Synthetic",
    }
    assert (
        await doctor.client.post("/api/v1/encounters", headers=doctor.headers, json=admit)
    ).status_code == 201
    await _set_plan(platform, doctor.org_id, "individual", status="active")
    r = await doctor.client.post("/api/v1/encounters", headers=doctor.headers, json=admit)
    assert r.status_code == 403 and r.json()["extra"]["feature"] == "discharge_summaries"
    ent = (await doctor.client.get("/api/v1/billing/entitlements", headers=doctor.headers)).json()
    assert ent["features"]["prescriptions"] and not ent["features"]["discharge_summaries"]


async def test_seat_limits(doctor: Account, platform: Account) -> None:
    await _set_plan(platform, doctor.org_id, "clinic", status="active", limit_overrides={"doctor_seats": 1})
    r = await doctor.client.post(
        "/api/v1/users",
        headers=doctor.headers,
        json={"email": unique_email("dr2"), "full_name": "Dr Second Synthetic", "roles": ["doctor"]},
    )
    assert r.status_code == 403 and r.json()["code"] == "limit_reached" and r.json()["extra"]["used"] == 1
    r = await doctor.client.post(
        "/api/v1/users",
        headers=doctor.headers,
        json={"email": unique_email("rx"), "full_name": "Front Desk Synthetic", "roles": ["receptionist"]},
    )
    assert r.status_code == 201


async def test_ai_audio_quota_and_lapsed_subscription(
    doctor: Account, platform: Account, owner_conn: Any
) -> None:
    patient = await _patient(doctor)
    rx = (
        await doctor.client.post(
            "/api/v1/prescriptions", headers=doctor.headers, json={"patient_id": patient["id"]}
        )
    ).json()
    await _set_plan(
        platform, doctor.org_id, "clinic", status="active", limit_overrides={"ai_audio_minutes": 1}
    )
    await owner_exec(
        "INSERT INTO ai_usage_records (id, created_at, organization_id, capability, provider, input_units, output_units,"
        " unit_type, latency_ms, is_mock, outcome) VALUES (gen_random_uuid(), now(), :o, 'asr', 'mock', 61000, 0,"
        " 'audio_ms', 10, true, 'success')",
        o=uuid.UUID(doctor.org_id),
    )
    usage = (await doctor.client.get("/api/v1/billing/usage", headers=doctor.headers)).json()
    audio = next(u for u in usage["usage"] if u["metric"] == "ai_audio_minutes")
    assert audio["used"] == 2 and audio["limit"] == 1 and audio["monthly"]
    stored = (
        await owner_conn.execute(
            text(
                "SELECT value FROM usage_counters WHERE organization_id = :o AND metric = 'ai_audio_minutes'"
            ),
            {"o": doctor.org_id},
        )
    ).scalar_one()
    assert stored == 2
    r = await doctor.client.post(
        f"/api/v1/prescriptions/{rx['id']}/dictation/audio",
        headers={**doctor.headers, "If-Match": f'"{rx["current_version"]}"'},
        files={"file": ("d.wav", _wav(), "audio/wav")},
        data={"language": "en"},
    )
    assert r.status_code == 403 and r.json()["code"] == "limit_reached"
    r = await doctor.client.post(
        f"/api/v1/prescriptions/{rx['id']}/dictation",
        headers={**doctor.headers, "If-Match": f'"{rx["current_version"]}"'},
        json={"text": "Paracetamol 650 mg twice daily for 3 days"},
    )
    assert r.status_code == 200  # typed dictation is not audio

    # Lapsed: records stay readable, new billable work is refused
    await _set_plan(platform, doctor.org_id, "clinic", status="cancelled")
    assert (
        await doctor.client.get(f"/api/v1/patients/{patient['id']}", headers=doctor.headers)
    ).status_code == 200
    assert (
        await doctor.client.get(f"/api/v1/prescriptions/{rx['id']}", headers=doctor.headers)
    ).status_code == 200
    r = await doctor.client.post(
        "/api/v1/prescriptions", headers=doctor.headers, json={"patient_id": patient["id"]}
    )
    assert r.status_code == 403 and "not active" in r.json()["detail"]
    ent = (await doctor.client.get("/api/v1/billing/entitlements", headers=doctor.headers)).json()
    assert ent["status"] == "cancelled" and not ent["in_good_standing"]


async def test_expired_trial_is_not_in_good_standing(doctor: Account, platform: Account) -> None:
    await _set_plan(
        platform, doctor.org_id, "clinic", status="trialing", current_period_end="2026-01-01T00:00:00Z"
    )
    ent = (await doctor.client.get("/api/v1/billing/entitlements", headers=doctor.headers)).json()
    assert ent["status"] == "expired" and not ent["in_good_standing"]


async def test_downgrade_stops_new_sync_jobs_without_blocking_approval(
    doctor: Account, platform: Account
) -> None:
    from tests.fakes.fhir_server import FhirState, build_fhir_app
    from tests.integration.test_ehr_integration import _connect, _test

    await doctor.client.put(
        "/api/v1/organizations/current", headers=doctor.headers, json={"operating_mode": "integrated"}
    )
    conn = await _connect(doctor, build_fhir_app(FhirState()))
    await _test(doctor, conn["id"])
    await _set_plan(platform, doctor.org_id, "clinic", status="active")
    await _ready_to_sign(doctor)
    await _signed_rx(doctor, (await _patient(doctor))["id"])  # approval succeeds
    jobs = (await doctor.client.get("/api/v1/integrations/jobs", headers=doctor.headers)).json()
    assert jobs == []


async def test_new_organizations_start_on_the_signup_plan(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core.config import get_settings
    from tests.conftest import register_verified

    monkeypatch.setattr(get_settings(), "signup_plan", "clinic")
    email = await register_verified(client)
    acct = await login(client, email)
    ent = (await acct.client.get("/api/v1/billing/entitlements", headers=acct.headers)).json()
    assert ent["plan_key"] == "clinic" and ent["status"] == "trialing" and ent["period_end"]
    assert not ent["features"]["ehr_integration"]
