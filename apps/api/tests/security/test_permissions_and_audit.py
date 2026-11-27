from __future__ import annotations

import io
from contextlib import redirect_stdout
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from tests.conftest import Account, invite_and_activate, synthetic_patient

API = "/api/v1"


async def test_receptionist_permission_matrix(doctor: Account) -> None:
    rec = await invite_and_activate(doctor, ["receptionist"])
    r = await rec.client.post(f"{API}/patients", headers=rec.headers, json=synthetic_patient())
    assert r.status_code == 201
    pid = r.json()["id"]
    # allowed
    assert (await rec.client.get(f"{API}/patients/{pid}", headers=rec.headers)).status_code == 200
    # forbidden: audit history, staff management, org settings
    assert (
        await rec.client.get(f"{API}/patients/{pid}/access-history", headers=rec.headers)
    ).status_code == 403
    assert (await rec.client.get(f"{API}/users", headers=rec.headers)).status_code == 403
    r = await rec.client.put(f"{API}/organizations/current", headers=rec.headers, json={"name": "Hijacked"})
    assert r.status_code == 403
    assert r.json()["code"] == "forbidden"


async def test_nurse_cannot_manage_staff(doctor: Account) -> None:
    nurse = await invite_and_activate(doctor, ["nurse"])
    r = await nurse.client.post(
        f"{API}/users",
        headers=nurse.headers,
        json={"email": "x.y@example.com", "full_name": "X Y", "roles": ["org_admin"]},
    )
    assert r.status_code == 403


async def test_org_admin_can_update_settings(doctor: Account) -> None:
    r = await doctor.client.put(
        f"{API}/organizations/current",
        headers=doctor.headers,
        json={"operating_mode": "hybrid", "audio_retention_days": 7},
    )
    assert r.status_code == 200
    assert r.json()["operating_mode"] == "hybrid" and r.json()["audio_retention_days"] == 7
    r = await doctor.client.put(
        f"{API}/organizations/current", headers=doctor.headers, json={"audio_retention_days": -1}
    )
    assert r.status_code == 422


async def test_audit_rows_written_and_append_only(doctor: Account, app_conn: Any, owner_conn: Any) -> None:
    r = await doctor.client.post(f"{API}/patients", headers=doctor.headers, json=synthetic_patient())
    pid = r.json()["id"]
    await doctor.client.get(f"{API}/patients/{pid}", headers=doctor.headers)
    actions = (
        (
            await owner_conn.execute(
                text("SELECT action FROM audit_logs WHERE patient_id = :p ORDER BY created_at"), {"p": pid}
            )
        )
        .scalars()
        .all()
    )
    assert actions[:2] == ["patient.create", "patient.read"]

    with pytest.raises(DBAPIError, match="permission denied"):
        await app_conn.execute(
            text("UPDATE audit_logs SET action = 'tampered' WHERE patient_id = :p"), {"p": pid}
        )
    await app_conn.rollback()
    with pytest.raises(DBAPIError, match="permission denied"):
        await app_conn.execute(text("DELETE FROM audit_logs WHERE patient_id = :p"), {"p": pid})


async def test_audit_metadata_contains_no_phi(doctor: Account, owner_conn: Any) -> None:
    data = synthetic_patient(given_name="Uniquephiname", phone="+91 91234 56789")
    r = await doctor.client.post(f"{API}/patients", headers=doctor.headers, json=data)
    pid = r.json()["id"]
    await doctor.client.put(f"{API}/patients/{pid}", headers=doctor.headers, json=data)
    blob = " ".join(
        (
            await owner_conn.execute(
                text("SELECT metadata::text FROM audit_logs WHERE patient_id = :p"), {"p": pid}
            )
        )
        .scalars()
        .all()
    )
    assert "Uniquephiname" not in blob and "91234" not in blob


async def test_logs_contain_no_patient_data(doctor: Account) -> None:
    buf = io.StringIO()
    with redirect_stdout(buf):
        r = await doctor.client.post(
            f"{API}/patients",
            headers=doctor.headers,
            json=synthetic_patient(given_name="Loggedname", phone="+91 93333 44444"),
        )
        assert r.status_code == 201
        await doctor.client.get(f"{API}/patients", headers=doctor.headers, params={"q": "Loggedname"})
    out = buf.getvalue()
    assert "Loggedname" not in out and "93333" not in out


async def test_security_headers_and_request_id(client: Any) -> None:
    r = await client.get(f"{API}/health/live")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert len(r.headers["x-request-id"]) >= 16
    r = await client.get(f"{API}/health/live", headers={"X-Request-ID": "abc123def456"})
    assert r.headers["x-request-id"] == "abc123def456"


async def test_internal_errors_are_generic(client: Any) -> None:
    r = await client.get(f"{API}/patients/not-a-uuid", headers={"Authorization": "Bearer x"})
    assert r.status_code in (401, 422)
    assert "Traceback" not in r.text
