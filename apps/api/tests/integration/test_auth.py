from __future__ import annotations

from typing import Any

from httpx import AsyncClient
from sqlalchemy import text

from app.core.email import memory_outbox
from tests.conftest import (
    STRONG_PASSWORD,
    Account,
    invite_and_activate,
    login,
    register_verified,
    token_from_last_email,
    unique_email,
)

API = "/api/v1"


def _csrf(client: AsyncClient) -> dict[str, str]:
    return {"X-CSRF-Token": client.cookies.get("cc_csrf") or ""}


async def test_register_verify_login_me(client: AsyncClient) -> None:
    email = await register_verified(client)
    acct = await login(client, email)
    assert set(acct.user["roles"]) == {"doctor", "org_admin"}
    assert "patient:write" in acct.user["permissions"]
    assert acct.user["organization"]["operating_mode"] == "standalone"
    r = await client.get(f"{API}/auth/me", headers=acct.headers)
    assert r.status_code == 200
    assert r.json()["email"] == email


async def test_login_before_verification_is_refused(client: AsyncClient) -> None:
    email = unique_email()
    r = await client.post(
        f"{API}/auth/register",
        json={
            "full_name": "Dr Test",
            "email": email,
            "password": STRONG_PASSWORD,
            "organization_name": "Test Clinic",
        },
    )
    assert r.status_code == 202
    r = await client.post(f"{API}/auth/login", json={"email": email, "password": STRONG_PASSWORD})
    assert r.status_code == 403
    assert r.json()["code"] == "email_not_verified"


async def test_register_existing_email_is_indistinguishable(client: AsyncClient) -> None:
    email = await register_verified(client)
    memory_outbox.clear()
    r = await client.post(
        f"{API}/auth/register",
        json={
            "full_name": "Someone Else",
            "email": email,
            "password": STRONG_PASSWORD,
            "organization_name": "Other",
        },
    )
    assert r.status_code == 202
    assert r.json()["message"].startswith("If this email can be registered")
    notice = memory_outbox.last_to(email)
    assert notice is not None and "token=" not in notice.body


async def test_weak_password_rejected_with_problem_json(client: AsyncClient) -> None:
    r = await client.post(
        f"{API}/auth/register",
        json={
            "full_name": "Dr Weak",
            "email": unique_email(),
            "password": "short",
            "organization_name": "Clinic",
        },
    )
    assert r.status_code == 422
    assert r.headers["content-type"].startswith("application/problem+json")
    assert r.json()["code"] == "validation_error"


async def test_unknown_email_and_wrong_password_same_response(client: AsyncClient) -> None:
    email = await register_verified(client)
    r1 = await client.post(f"{API}/auth/login", json={"email": unique_email(), "password": STRONG_PASSWORD})
    r2 = await client.post(f"{API}/auth/login", json={"email": email, "password": "Wrong-Password-123"})
    assert r1.status_code == r2.status_code == 401
    assert r1.json()["detail"] == r2.json()["detail"]


async def test_lockout_after_repeated_failures(client: AsyncClient) -> None:
    email = await register_verified(client)
    for _ in range(5):
        r = await client.post(f"{API}/auth/login", json={"email": email, "password": "Wrong-Password-123"})
        assert r.status_code == 401
    # Correct password is refused while locked.
    r = await client.post(f"{API}/auth/login", json={"email": email, "password": STRONG_PASSWORD})
    assert r.status_code == 401


async def test_login_rate_limited(client: AsyncClient) -> None:
    statuses = []
    for _ in range(12):
        r = await client.post(f"{API}/auth/login", json={"email": unique_email(), "password": "x"})
        statuses.append(r.status_code)
    assert 429 in statuses
    assert statuses[-1] == 429


async def test_refresh_rotates_and_detects_reuse(client: AsyncClient, owner_conn: Any) -> None:
    email = await register_verified(client)
    await login(client, email)
    first_refresh = client.cookies.get("cc_refresh")

    r = await client.post(f"{API}/auth/refresh", headers=_csrf(client))
    assert r.status_code == 200, r.text
    new_access = r.json()["access_token"]
    assert client.cookies.get("cc_refresh") != first_refresh

    # Replaying the old (rotated) token after the grace window revokes the whole family.
    await owner_conn.execute(
        text("UPDATE auth_sessions SET rotated_at = now() - interval '1 minute' WHERE rotated_at IS NOT NULL")
    )
    await owner_conn.commit()
    client.cookies.set("cc_refresh", first_refresh or "", domain="testserver.local", path="/api/v1/auth")
    r = await client.post(f"{API}/auth/refresh", headers=_csrf(client))
    assert r.status_code == 401
    r = await client.get(f"{API}/auth/me", headers={"Authorization": f"Bearer {new_access}"})
    assert r.status_code == 401, "new session in the same family must be revoked after reuse"


async def test_refresh_requires_csrf(client: AsyncClient) -> None:
    email = await register_verified(client)
    await login(client, email)
    r = await client.post(f"{API}/auth/refresh")
    assert r.status_code == 403


async def test_logout_revokes_session(client: AsyncClient) -> None:
    email = await register_verified(client)
    acct = await login(client, email)
    r = await client.post(f"{API}/auth/logout", headers=_csrf(client))
    assert r.status_code == 204
    r = await client.get(f"{API}/auth/me", headers=acct.headers)
    assert r.status_code == 401


async def test_tampered_token_rejected(client: AsyncClient, doctor: Account) -> None:
    head, payload, sig = doctor.access_token.split(".")
    tampered = f"{head}.{payload}.{sig[10:]}{sig[:10]}"  # rotated: always a different signature
    r = await client.get(f"{API}/auth/me", headers={"Authorization": f"Bearer {tampered}"})
    assert r.status_code == 401


async def test_forgot_and_reset_password_revokes_sessions(client: AsyncClient) -> None:
    email = await register_verified(client)
    acct = await login(client, email)
    r = await client.post(f"{API}/auth/forgot-password", json={"email": email})
    assert r.status_code == 202
    token = token_from_last_email(email)
    r = await client.post(
        f"{API}/auth/reset-password", json={"token": token, "new_password": "A-Brand-New-Passphrase-7"}
    )
    assert r.status_code == 200
    assert (await client.get(f"{API}/auth/me", headers=acct.headers)).status_code == 401
    # token is single use
    r = await client.post(
        f"{API}/auth/reset-password", json={"token": token, "new_password": "Another-New-Passphrase-8"}
    )
    assert r.status_code == 400
    await login(client, email, "A-Brand-New-Passphrase-7")


async def test_forgot_password_unknown_email_same_response(client: AsyncClient) -> None:
    r = await client.post(f"{API}/auth/forgot-password", json={"email": unique_email()})
    assert r.status_code == 202
    assert memory_outbox.messages == []


async def test_invite_accept_and_disable(client: AsyncClient, doctor: Account) -> None:
    nurse = await invite_and_activate(doctor, ["nurse"])
    assert nurse.user["roles"] == ["nurse"]
    assert "note:approve" not in nurse.user["permissions"]
    r = await client.get(f"{API}/users", headers=doctor.headers)
    assert any(u["email"] == nurse.email for u in r.json())

    r = await client.delete(f"{API}/users/{nurse.user['id']}", headers=doctor.headers)
    assert r.status_code == 204
    assert (await client.get(f"{API}/auth/me", headers=nurse.headers)).status_code == 401


async def test_admin_cannot_disable_self_or_drop_own_admin_role(client: AsyncClient, doctor: Account) -> None:
    uid = doctor.user["id"]
    assert (await client.delete(f"{API}/users/{uid}", headers=doctor.headers)).status_code == 400
    r = await client.put(f"{API}/users/{uid}", headers=doctor.headers, json={"roles": ["doctor"]})
    assert r.status_code == 400
