"""Phase 6.2: departments, custom roles, sessions, audit viewer, shared phrases."""

from __future__ import annotations

from typing import Any

from tests.conftest import STRONG_PASSWORD, Account, login, token_from_last_email, unique_email


async def _invite(admin: Account, roles: list[str], **extra: Any) -> tuple[str, dict[str, Any]]:
    email = unique_email("staff")
    r = await admin.client.post(
        "/api/v1/users",
        headers=admin.headers,
        json={"email": email, "full_name": "Synthetic Staff", "roles": roles, **extra},
    )
    assert r.status_code == 201, r.text
    return email, dict(r.json())


async def _accept(admin: Account, email: str) -> Account:
    r = await admin.client.post(
        "/api/v1/auth/accept-invite",
        json={"token": token_from_last_email(email), "password": STRONG_PASSWORD},
    )
    assert r.status_code == 200, r.text
    return await login(admin.client, email)


async def test_departments_and_assignment(doctor: Account, other_org_doctor: Account) -> None:
    r = await doctor.client.post(
        "/api/v1/departments", headers=doctor.headers, json={"name": "Cardiology", "code": "CARD"}
    )
    assert r.status_code == 201, r.text
    card = r.json()["id"]
    sub = (
        await doctor.client.post(
            "/api/v1/departments", headers=doctor.headers, json={"name": "Cath lab", "parent_id": card}
        )
    ).json()
    assert sub["parent_id"] == card
    _, user = await _invite(doctor, ["nurse"], department_id=card)
    depts = {
        d["name"]: d for d in (await doctor.client.get("/api/v1/departments", headers=doctor.headers)).json()
    }
    assert depts["Cardiology"]["members"] == 1
    r = await doctor.client.delete(f"/api/v1/departments/{card}", headers=doctor.headers)
    assert r.status_code == 409  # staff still assigned
    r = await doctor.client.put(
        f"/api/v1/users/{user['id']}", headers=doctor.headers, json={"clear_department": True}
    )
    assert r.status_code == 200
    assert (
        await doctor.client.delete(f"/api/v1/departments/{card}", headers=doctor.headers)
    ).status_code == 204
    assert (
        await other_org_doctor.client.get("/api/v1/departments", headers=other_org_doctor.headers)
    ).json() == []
    r = await other_org_doctor.client.post(
        "/api/v1/users",
        headers=other_org_doctor.headers,
        json={
            "email": unique_email(),
            "full_name": "Cross Org",
            "roles": ["nurse"],
            "department_id": sub["id"],
        },
    )
    assert r.status_code == 400  # another organization's department


async def test_custom_roles_are_private_and_cannot_escalate(
    doctor: Account, other_org_doctor: Account
) -> None:
    perms = {
        p["key"] for p in (await doctor.client.get("/api/v1/permissions", headers=doctor.headers)).json()
    }
    assert "patient:read" in perms
    r = await doctor.client.post(
        "/api/v1/admin/roles",
        headers=doctor.headers,
        json={"name": "Records clerk", "permissions": ["patient:read", "document:read"]},
    )
    assert r.status_code == 201, r.text
    role = r.json()
    assert role["key"].startswith("custom_records_clerk_") and not role["is_system"]
    # Doctors/org admins do not hold super-admin-only grants beyond their own permissions
    r = await doctor.client.post(
        "/api/v1/admin/roles",
        headers=doctor.headers,
        json={"name": "Too much", "permissions": ["patient:read", "made:up"]},
    )
    assert r.status_code == 400

    email, user = await _invite(doctor, [role["key"]])
    assert user["roles"] == [role["key"]]
    clerk = await _accept(doctor, email)
    me = (await clerk.client.get("/api/v1/auth/me", headers=clerk.headers)).json()
    assert set(me["permissions"]) == {"patient:read", "document:read"}
    assert (
        await clerk.client.post("/api/v1/patients", headers=clerk.headers, json={"given_name": "X"})
    ).status_code == 403

    # Another organization neither sees nor can assign it
    others = [
        r["key"]
        for r in (
            await other_org_doctor.client.get("/api/v1/admin/roles", headers=other_org_doctor.headers)
        ).json()
    ]
    assert role["key"] not in others
    r = await other_org_doctor.client.post(
        "/api/v1/users",
        headers=other_org_doctor.headers,
        json={"email": unique_email(), "full_name": "Cross Org", "roles": [role["key"]]},
    )
    assert r.status_code == 400 and "Unknown roles" in r.json()["detail"]

    # Changing a role's permissions signs its members out; a role in use cannot be deleted
    r = await doctor.client.patch(
        f"/api/v1/admin/roles/{role['id']}",
        headers=doctor.headers,
        json={"name": "Records clerk", "permissions": ["patient:read"]},
    )
    assert r.status_code == 200 and r.json()["members"] == 1
    assert (await clerk.client.get("/api/v1/auth/me", headers=clerk.headers)).status_code == 401
    assert (
        await doctor.client.delete(f"/api/v1/admin/roles/{role['id']}", headers=doctor.headers)
    ).status_code == 409
    system = next(
        r
        for r in (await doctor.client.get("/api/v1/admin/roles", headers=doctor.headers)).json()
        if r["key"] == "doctor"
    )
    assert (
        await doctor.client.patch(
            f"/api/v1/admin/roles/{system['id']}",
            headers=doctor.headers,
            json={"name": "x y", "permissions": ["patient:read"]},
        )
    ).status_code == 404


async def test_custom_role_cannot_grant_more_than_the_creator_holds(doctor: Account) -> None:
    r = await doctor.client.post(
        "/api/v1/admin/roles",
        headers=doctor.headers,
        json={"name": "Admin-lite", "permissions": ["user:manage", "patient:read"]},
    )
    role = r.json()
    email, _ = await _invite(doctor, [role["key"]])
    lite = await _accept(doctor, email)
    r = await lite.client.post(
        "/api/v1/admin/roles",
        headers=lite.headers,
        json={"name": "Escalate", "permissions": ["billing:manage"]},
    )
    assert r.status_code == 403 and "only grant permissions you hold" in r.json()["detail"]


async def test_sessions_force_logout_and_audit_viewer(doctor: Account, other_org_doctor: Account) -> None:
    email, user = await _invite(doctor, ["receptionist"])
    desk = await _accept(doctor, email)
    sessions = (
        await doctor.client.get(f"/api/v1/admin/users/{user['id']}/sessions", headers=doctor.headers)
    ).json()
    assert len(sessions) >= 1 and not sessions[0]["current"]
    assert (
        await doctor.client.post(f"/api/v1/admin/users/{user['id']}/sessions/revoke", headers=doctor.headers)
    ).status_code == 204
    assert (await desk.client.get("/api/v1/auth/me", headers=desk.headers)).status_code == 401
    assert (
        await other_org_doctor.client.get(
            f"/api/v1/admin/users/{user['id']}/sessions", headers=other_org_doctor.headers
        )
    ).status_code == 404

    log = (
        await doctor.client.get("/api/v1/admin/audit", headers=doctor.headers, params={"action": "user."})
    ).json()
    actions = {e["action"] for e in log}
    assert {"user.invite", "user.force_logout"} <= actions
    assert all(e["action"].startswith("user.") for e in log)
    theirs = (
        await other_org_doctor.client.get("/api/v1/admin/audit", headers=other_org_doctor.headers)
    ).json()
    assert not any(e["resource_id"] == user["id"] for e in theirs)
    reads = (
        await doctor.client.get(
            "/api/v1/admin/audit", headers=doctor.headers, params={"action": "audit.read"}
        )
    ).json()
    assert reads  # reading the audit log is itself audited


async def test_note_phrases_private_and_shared(doctor: Account) -> None:
    mine = await doctor.client.post(
        "/api/v1/templates/phrases",
        headers=doctor.headers,
        json={
            "section": "follow_up_instructions",
            "title": "Review",
            "text": "Review after one week with reports.",
        },
    )
    assert mine.status_code == 201 and mine.json()["shared"] is False
    shared = await doctor.client.post(
        "/api/v1/templates/phrases",
        headers=doctor.headers,
        json={
            "section": "treatment_plan",
            "title": "Hydration",
            "text": "Oral fluids as advised.",
            "shared": True,
        },
    )
    assert shared.status_code == 201 and shared.json()["shared"] is True
    bad = await doctor.client.post(
        "/api/v1/templates/phrases",
        headers=doctor.headers,
        json={"section": "nonsense", "title": "X y", "text": "Z z"},
    )
    assert bad.status_code == 400
    email, _ = await _invite(doctor, ["doctor"])
    colleague = await _accept(doctor, email)
    visible = {
        p["title"]
        for p in (await colleague.client.get("/api/v1/templates/phrases", headers=colleague.headers)).json()
    }
    assert visible == {"Hydration"}  # shared yes, another doctor's private phrase no
    r = await colleague.client.post(
        "/api/v1/templates/phrases",
        headers=colleague.headers,
        json={"section": "treatment_plan", "title": "Org wide", "text": "Text here", "shared": True},
    )
    assert r.status_code == 403
