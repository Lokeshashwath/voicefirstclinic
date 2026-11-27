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
