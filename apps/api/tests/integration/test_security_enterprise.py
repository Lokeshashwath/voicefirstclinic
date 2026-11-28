"""Phase 6.3: MFA and step-up, deletion with two approvers and legal hold, DPDP export and corrections,
retention, tenant suspension, upload scanning."""

from __future__ import annotations

import asyncio
import io
import json
import uuid
import zipfile
from typing import Any

import pytest

from app.core import totp
from tests.conftest import STRONG_PASSWORD, Account, login, token_from_last_email, unique_email
from tests.integration.test_billing import platform  # noqa: F401  (fixture)
from tests.integration.test_ehr_integration import owner_exec
from tests.integration.test_history import _signed_rx
from tests.integration.test_prescriptions import PNG, _dictate, _if, _patient, _ready_to_sign

API = "/api/v1"


async def _enable_mfa(acct: Account) -> tuple[str, list[str]]:
    setup = (await acct.client.post(f"{API}/auth/mfa/setup", headers=acct.headers)).json()
    assert setup["otpauth_uri"].startswith("otpauth://totp/")
    secret = setup["secret"]
    bad = await acct.client.post(f"{API}/auth/mfa/enable", headers=acct.headers, json={"code": "000000"})
    assert bad.status_code == 400
    r = await acct.client.post(
        f"{API}/auth/mfa/enable",
        headers=acct.headers,
        json={"code": totp.code_at(secret, totp.current_step())},
    )
    assert r.status_code == 200, r.text
    return secret, r.json()["recovery_codes"]


async def _signed_draft(acct: Account) -> dict[str, Any]:
    p = await _patient(acct)
    rx = (
        await acct.client.post(f"{API}/prescriptions", headers=acct.headers, json={"patient_id": p["id"]})
    ).json()
    rx = await _dictate(
        acct, rx, "Prescribe Paracetamol 650 mg, one tablet twice daily after food for three days"
    )
    item = rx["content"]["items"][0]
    return dict(
        (
            await acct.client.post(
                f"{API}/prescriptions/{rx['id']}/items/{item['id']}/verify",
                headers={**acct.headers, **_if(rx)},
            )
        ).json()
    )


async def test_mfa_sign_in_recovery_codes_and_step_up(
    doctor: Account, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret, codes = await _enable_mfa(doctor)
    assert (
        len(codes) == 10
        and (await doctor.client.get(f"{API}/auth/me", headers=doctor.headers)).json()["mfa_enabled"]
    )

    # Sign-in now needs the second factor
    r = await doctor.client.post(
        f"{API}/auth/login", json={"email": doctor.email, "password": STRONG_PASSWORD}
    )
    assert r.status_code == 200 and r.json()["mfa_required"] is True and "access_token" not in r.json()
    challenge = r.json()["challenge"]
    assert (
        await doctor.client.post(f"{API}/auth/login/mfa", json={"challenge": challenge, "code": "123456"})
    ).status_code == 401
    step = totp.current_step() + 1  # the enabling code's step is used up (no replay)
    r = await doctor.client.post(
        f"{API}/auth/login/mfa", json={"challenge": challenge, "code": totp.code_at(secret, step)}
    )
    assert r.status_code == 200, r.text
    session = Account(
        email=doctor.email,
        password=STRONG_PASSWORD,
        access_token=r.json()["access_token"],
        user=r.json()["user"],
        client=doctor.client,
    )
    replay = await doctor.client.post(
        f"{API}/auth/login", json={"email": doctor.email, "password": STRONG_PASSWORD}
    )
    r = await doctor.client.post(
        f"{API}/auth/login/mfa",
        json={"challenge": replay.json()["challenge"], "code": totp.code_at(secret, step)},
    )
    assert r.status_code == 401  # the same code cannot be used twice

    # A recovery code works once
    again = await doctor.client.post(
        f"{API}/auth/login", json={"email": doctor.email, "password": STRONG_PASSWORD}
    )
    ok = await doctor.client.post(
        f"{API}/auth/login/mfa", json={"challenge": again.json()["challenge"], "code": codes[0]}
    )
    assert ok.status_code == 200
    again = await doctor.client.post(
        f"{API}/auth/login", json={"email": doctor.email, "password": STRONG_PASSWORD}
    )
    assert (
        await doctor.client.post(
            f"{API}/auth/login/mfa", json={"challenge": again.json()["challenge"], "code": codes[0]}
        )
    ).status_code == 401
    assert (await doctor.client.get(f"{API}/auth/mfa", headers=session.headers)).json()[
        "recovery_codes_left"
    ] == 9

    # Step-up: approving needs a second factor proven within the window
    await _ready_to_sign(session)
    rx = await _signed_draft(session)
    await owner_exec(
        "UPDATE auth_sessions SET mfa_verified_at = now() - interval '1 hour' WHERE user_id = :u",
        u=uuid.UUID(session.user["id"]),
    )
    r = await session.client.post(
        f"{API}/prescriptions/{rx['id']}/approve", headers={**session.headers, **_if(rx)}
    )
    assert r.status_code == 403 and r.json()["code"] == "step_up_required"
    monkeypatch.setattr(totp, "current_step", lambda now=None: step + 1)  # 30 seconds later
    r = await session.client.post(
        f"{API}/auth/step-up", headers=session.headers, json={"code": totp.code_at(secret, step + 1)}
    )
    assert r.status_code == 200 and r.json()["step_up_valid_until"]
    r = await session.client.post(
        f"{API}/prescriptions/{rx['id']}/approve", headers={**session.headers, **_if(rx)}
    )
    assert r.status_code == 200, r.text


async def test_org_policy_requires_mfa_for_approvers(doctor: Account) -> None:
    await _ready_to_sign(doctor)
    rx = await _signed_draft(doctor)
    r = await doctor.client.put(
        f"{API}/privacy/settings", headers=doctor.headers, json={"require_mfa_for_approvers": True}
    )
    assert r.status_code == 200 and r.json()["require_mfa_for_approvers"]
    r = await doctor.client.post(
        f"{API}/prescriptions/{rx['id']}/approve", headers={**doctor.headers, **_if(rx)}
    )
    assert r.status_code == 403 and r.json()["code"] == "mfa_setup_required"
    assert (
        await doctor.client.get(f"{API}/patients", headers=doctor.headers)
    ).status_code == 200  # reading is unaffected


async def _second_admin(admin: Account) -> Account:
    email = unique_email("admin2")
    r = await admin.client.post(
        f"{API}/users",
        headers=admin.headers,
        json={"email": email, "full_name": "Second Admin", "roles": ["org_admin"]},
    )
    assert r.status_code == 201
    await admin.client.post(
        f"{API}/auth/accept-invite", json={"token": token_from_last_email(email), "password": STRONG_PASSWORD}
    )
    return await login(admin.client, email)


async def test_deletion_needs_a_second_admin_and_respects_legal_hold(
    doctor: Account, owner_conn: Any
) -> None:
    from sqlalchemy import text

    await _ready_to_sign(doctor)
    p = await _patient(doctor, phone="+91 98450 12345")
    await _signed_rx(doctor, p["id"])  # creates a stored PDF
    scope = {"audio": True, "transcripts": True, "documents": True, "identity": True}
    req = (
        await doctor.client.post(
            f"{API}/privacy/deletion-requests",
            headers=doctor.headers,
            json={"patient_id": p["id"], "scope": scope, "reason": "Patient asked for erasure (synthetic)."},
        )
    ).json()
    assert req["status"] == "requested"
    r = await doctor.client.post(
        f"{API}/privacy/deletion-requests/{req['id']}/approve", headers=doctor.headers
    )
    assert r.status_code == 403 and "different administrator" in r.json()["detail"]

    second = await _second_admin(doctor)
    r = await second.client.put(
        f"{API}/privacy/patients/{p['id']}/legal-hold",
        headers=second.headers,
        json={"on": True, "reason": "Pending medico-legal case"},
    )
    assert r.status_code == 204
    r = await second.client.post(
        f"{API}/privacy/deletion-requests/{req['id']}/approve", headers=second.headers
    )
    assert r.status_code == 409 and "legal hold" in r.json()["detail"]
    await second.client.put(
        f"{API}/privacy/patients/{p['id']}/legal-hold", headers=second.headers, json={"on": False}
    )

    r = await second.client.post(
        f"{API}/privacy/deletion-requests/{req['id']}/approve", headers=second.headers
    )
    assert r.status_code == 200, r.text
    cert = r.json()["certificate"]
    assert (
        r.json()["status"] == "executed"
        and cert["counts"]["documents_shredded"] >= 1
        and cert["counts"]["identity_anonymized"] == 1
    )
    assert len(cert["sha256"]) == 64 and "statutory retention" in cert["retained"]
    assert (await doctor.client.get(f"{API}/patients/{p['id']}", headers=doctor.headers)).status_code == 404
    row = (
        await owner_conn.execute(
            text("SELECT given_name, phone_enc, phone_hash FROM patients WHERE id = :i"), {"i": p["id"]}
        )
    ).one()
    assert row == ("Deleted", None, None)
    docs = (
        await owner_conn.execute(
            text("SELECT count(*) FROM medical_documents WHERE patient_id = :i AND deleted_at IS NULL"),
            {"i": p["id"]},
        )
    ).scalar_one()
    assert docs == 0
    rx_kept = (
        await owner_conn.execute(
            text("SELECT count(*) FROM prescriptions WHERE patient_id = :i AND status = 'approved'"),
            {"i": p["id"]},
        )
    ).scalar_one()
    assert rx_kept == 1  # signed clinical documents are retained
    logged = (
        await owner_conn.execute(
            text(
                "SELECT metadata->>'certificate_sha256' FROM audit_logs WHERE action = 'privacy.deletion_executed' AND resource_id = :i"
            ),
            {"i": req["id"]},
        )
    ).scalar_one()
    assert logged == cert["sha256"]
    r = await second.client.post(
        f"{API}/privacy/deletion-requests/{req['id']}/approve", headers=second.headers
    )
    assert r.status_code == 409


async def test_dpdp_export_corrections_and_retention(doctor: Account) -> None:
    await doctor.client.put(
        f"{API}/privacy/settings",
        headers=doctor.headers,
        json={
            "grievance_contact": {"name": "Grievance Officer", "email": "grievance@example.com"},
            "staged_records_retention_days": 30,
        },
    )
    await _ready_to_sign(doctor)
    p = await _patient(doctor)
    await doctor.client.post(
        f"{API}/patients/{p['id']}/allergies",
        headers=doctor.headers,
        json={"substance_text": "Penicillin", "severity": "severe"},
    )
    await _signed_rx(doctor, p["id"])
    r = await doctor.client.get(f"{API}/privacy/patients/{p['id']}/export", headers=doctor.headers)
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    z = zipfile.ZipFile(io.BytesIO(r.content))
    data = json.loads(z.read("data.json"))
    assert data["patient"]["mrn"] == p["mrn"] and data["allergies"][0]["substance_text"] == "Penicillin"
    assert data["grievance_contact"]["email"] == "grievance@example.com" and data["prescriptions"]
    assert any(n.startswith("documents/") and n.endswith(".pdf") for n in z.namelist())

    c = (
        await doctor.client.post(
            f"{API}/privacy/correction-requests",
            headers=doctor.headers,
            json={
                "patient_id": p["id"],
                "details": "Date of birth is wrong (synthetic)",
                "received_via": "email",
            },
        )
    ).json()
    r = await doctor.client.post(
        f"{API}/privacy/correction-requests/{c['id']}/resolve",
        headers=doctor.headers,
        json={"outcome": "corrected", "response": "Updated after checking ID."},
    )
    assert r.json()["status"] == "corrected"
    assert (
        await doctor.client.post(
            f"{API}/privacy/correction-requests/{c['id']}/resolve",
            headers=doctor.headers,
            json={"outcome": "declined", "response": "x y z"},
        )
    ).status_code == 409

    report = (await doctor.client.post(f"{API}/privacy/retention/run", headers=doctor.headers)).json()
    assert set(report["counts"]) == {"audio_files_deleted", "staged_records_deleted"}
    settings = (await doctor.client.get(f"{API}/privacy/settings", headers=doctor.headers)).json()
    assert (
        settings["retention_reports"][0]["trigger"] == "manual"
        and settings["staged_records_retention_days"] == 30
    )


async def test_suspended_organization_cannot_sign_in(doctor: Account, platform: Account) -> None:  # noqa: F811
    r = await platform.client.post(
        f"{API}/admin/organizations/{doctor.org_id}/suspend",
        headers=platform.headers,
        json={"reason": "Unpaid invoices (synthetic)"},
    )
    assert r.status_code == 200 and r.json()["status"] == "suspended"
    assert (
        await doctor.client.get(f"{API}/auth/me", headers=doctor.headers)
    ).status_code == 401  # sessions revoked
    r = await doctor.client.post(
        f"{API}/auth/login", json={"email": doctor.email, "password": STRONG_PASSWORD}
    )
    assert r.status_code == 401 and "suspended" in r.json()["detail"]
    await platform.client.post(
        f"{API}/admin/organizations/{doctor.org_id}/reactivate", headers=platform.headers
    )
    assert (
        await doctor.client.post(
            f"{API}/auth/login", json={"email": doctor.email, "password": STRONG_PASSWORD}
        )
    ).status_code == 200


async def _fake_clamd(verdict: bytes) -> asyncio.Server:
    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.readuntil(b"\0")
        while True:
            size = int.from_bytes(await reader.readexactly(4), "big")
            if size == 0:
                break
            await reader.readexactly(size)
        writer.write(b"stream: " + verdict + b"\0")
        await writer.drain()
        writer.close()

    return await asyncio.start_server(handle, "127.0.0.1", 0)


async def test_upload_scanning_fails_closed(doctor: Account, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.config import get_settings

    s = get_settings()
    upload = {"file": ("sig.png", PNG, "image/png")}
    infected = await _fake_clamd(b"Eicar-Test-Signature FOUND")
    monkeypatch.setattr(s, "upload_scanner", "clamav")
    monkeypatch.setattr(s, "clamav_port", int(infected.sockets[0].getsockname()[1]))
    r = await doctor.client.put(f"{API}/users/me/signature", headers=doctor.headers, files=upload)
    assert r.status_code == 422 and r.json()["code"] == "file_rejected"
    infected.close()
    clean = await _fake_clamd(b"OK")
    monkeypatch.setattr(s, "clamav_port", int(clean.sockets[0].getsockname()[1]))
    assert (
        await doctor.client.put(f"{API}/users/me/signature", headers=doctor.headers, files=upload)
    ).status_code == 200
    clean.close()
    monkeypatch.setattr(s, "clamav_port", 1)  # nothing listening: refuse rather than accept unscanned
    r = await doctor.client.put(f"{API}/users/me/signature", headers=doctor.headers, files=upload)
    assert r.status_code == 503
