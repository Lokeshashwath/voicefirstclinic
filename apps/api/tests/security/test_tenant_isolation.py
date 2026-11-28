"""Tenant isolation: org B must never see or change org A's data (API layer AND database layer)."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from tests.conftest import Account, synthetic_patient

API = "/api/v1"


@pytest.fixture
async def org_a_patient(doctor: Account) -> dict[str, Any]:
    r = await doctor.client.post(
        f"{API}/patients",
        headers=doctor.headers,
        json=synthetic_patient(given_name="Isolation", family_name="Target"),
    )
    assert r.status_code == 201
    patient = r.json()
    r = await doctor.client.post(
        f"{API}/patients/{patient['id']}/allergies", headers=doctor.headers, json={"substance_text": "Sulfa"}
    )
    patient["allergy_id"] = r.json()["id"]
    return patient


async def test_api_cross_tenant_reads_return_404(
    org_a_patient: dict[str, Any], other_org_doctor: Account
) -> None:
    b, pid = other_org_doctor, org_a_patient["id"]
    for path in (
        f"/patients/{pid}",
        f"/patients/{pid}/timeline",
        f"/patients/{pid}/allergies",
        f"/patients/{pid}/conditions",
        f"/patients/{pid}/medications",
        f"/patients/{pid}/access-history",
    ):
        r = await b.client.get(f"{API}{path}", headers=b.headers)
        assert r.status_code == 404, path


async def test_api_cross_tenant_writes_return_404(
    org_a_patient: dict[str, Any], other_org_doctor: Account
) -> None:
    b, pid = other_org_doctor, org_a_patient["id"]
    r = await b.client.put(f"{API}/patients/{pid}", headers=b.headers, json=synthetic_patient())
    assert r.status_code == 404
    r = await b.client.post(
        f"{API}/patients/{pid}/allergies", headers=b.headers, json={"substance_text": "X"}
    )
    assert r.status_code == 404
    r = await b.client.put(
        f"{API}/patients/{pid}/allergies/{org_a_patient['allergy_id']}",
        headers=b.headers,
        json={"substance_text": "Changed"},
    )
    assert r.status_code == 404
    r = await b.client.delete(
        f"{API}/patients/{pid}/allergies/{org_a_patient['allergy_id']}", headers=b.headers
    )
    assert r.status_code == 404


async def test_api_search_and_duplicates_do_not_leak(
    org_a_patient: dict[str, Any], other_org_doctor: Account
) -> None:
    b = other_org_doctor
    for q in ("Isolation", org_a_patient["mrn"], org_a_patient["phone"]):
        r = await b.client.get(f"{API}/patients", headers=b.headers, params={"q": q})
        assert org_a_patient["id"] not in [i["id"] for i in r.json()["items"]], q
    r = await b.client.get(f"{API}/patients", headers=b.headers)
    assert org_a_patient["id"] not in [i["id"] for i in r.json()["items"]]
    r = await b.client.post(
        f"{API}/patients/duplicates/check",
        headers=b.headers,
        json={"given_name": "Isolation", "family_name": "Target", "phone": org_a_patient["phone"]},
    )
    assert r.json()["candidates"] == []


async def test_api_cross_tenant_staff_management(doctor: Account, other_org_doctor: Account) -> None:
    b = other_org_doctor
    a_user_id = doctor.user["id"]
    assert (await b.client.get(f"{API}/users/{a_user_id}", headers=b.headers)).status_code == 404
    assert (await b.client.delete(f"{API}/users/{a_user_id}", headers=b.headers)).status_code == 404
    users = (await b.client.get(f"{API}/users", headers=b.headers)).json()
    assert a_user_id not in [u["id"] for u in users]


async def test_dashboard_counts_are_per_tenant(
    org_a_patient: dict[str, Any], other_org_doctor: Account
) -> None:
    r = await other_org_doctor.client.get(f"{API}/dashboard/summary", headers=other_org_doctor.headers)
    widgets = {w["key"]: w for w in r.json()["widgets"]}
    assert widgets["total_patients"]["value"] == 0


async def test_rls_blocks_rows_without_tenant_context(org_a_patient: dict[str, Any], app_conn: Any) -> None:
    """Even a query that forgets WHERE organization_id returns nothing without a tenant context."""
    count = (await app_conn.execute(text("SELECT count(*) FROM patients"))).scalar_one()
    assert count == 0


async def test_rls_blocks_other_tenant(
    org_a_patient: dict[str, Any], doctor: Account, other_org_doctor: Account, app_conn: Any
) -> None:
    await app_conn.execute(
        text("SELECT set_config('app.current_org_id', :o, false)"), {"o": other_org_doctor.org_id}
    )
    rows = (
        await app_conn.execute(text("SELECT id FROM patients WHERE id = :p"), {"p": org_a_patient["id"]})
    ).all()
    assert rows == []
    await app_conn.execute(text("SELECT set_config('app.current_org_id', :o, false)"), {"o": doctor.org_id})
    rows = (
        await app_conn.execute(text("SELECT id FROM patients WHERE id = :p"), {"p": org_a_patient["id"]})
    ).all()
    assert len(rows) == 1


async def test_rls_rejects_writes_into_another_tenant(
    doctor: Account, other_org_doctor: Account, app_conn: Any
) -> None:
    await app_conn.execute(
        text("SELECT set_config('app.current_org_id', :o, false)"), {"o": other_org_doctor.org_id}
    )
    with pytest.raises(DBAPIError, match="row-level security"):
        await app_conn.execute(
            text(
                "INSERT INTO patients (id, organization_id, mrn, given_name, full_name_search) "
                "VALUES (:id, :org, 'PX', 'Evil', 'evil')"
            ),
            {"id": str(uuid.uuid4()), "org": doctor.org_id},
        )


async def test_app_role_is_not_superuser_and_cannot_bypass_rls(app_conn: Any) -> None:
    row = (
        await app_conn.execute(
            text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")
        )
    ).one()
    assert row == (False, False)


async def test_every_tenant_table_has_row_level_security(owner_conn: Any) -> None:
    """Any table with an organization_id column must have RLS enabled (and forced, unless it is a
    global-read reference table) and must be listed in the registry. Catches a new table that forgot RLS."""
    from app.models_registry import GLOBAL_READ_TABLES, OWNER_CLAIM_TABLES, RLS_TABLES

    rows = (
        await owner_conn.execute(
            text(
                "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity, "
                "(SELECT count(*) FROM pg_policy p WHERE p.polrelid = c.oid) AS policies "
                "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                "JOIN pg_attribute a ON a.attrelid = c.oid AND a.attname = 'organization_id' AND NOT a.attisdropped "
                "WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p') AND NOT c.relispartition"
            )
        )
    ).all()
    tables = {r[0]: r for r in rows}
    # Not tenant data, or protected another way: users/auth (looked up before a tenant is known, scoped in
    # the auth service), audit_logs (append-only, partitioned), roles (system roles today; Phase 6 adds
    # organization custom roles and must give this table global-read RLS like medicine_catalogue).
    exempt = {"users", "audit_logs", "auth_sessions", "auth_tokens", "org_sequences", "user_roles", "roles"}
    for name, (_, enabled, forced, policies) in tables.items():
        if name in exempt:
            continue
        assert name in RLS_TABLES, f"{name} has organization_id but is not in RLS_TABLES"
        assert enabled and policies >= 1, f"{name} has no row-level security policy"
        if name not in GLOBAL_READ_TABLES and name not in OWNER_CLAIM_TABLES:
            assert forced, f"{name} must FORCE row-level security"
