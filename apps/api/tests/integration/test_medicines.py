"""Medicine catalogue: search, trusted vs fuzzy matching, organization-local entries, global rows read-only."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from tests.conftest import Account, invite_and_activate

API = "/api/v1/medicines"


async def _search(acct: Account, q: str) -> list[dict[str, Any]]:
    r = await acct.client.get(API, headers=acct.headers, params={"q": q})
    assert r.status_code == 200, r.text
    return r.json()


async def test_search_finds_generic_brand_and_synonym(doctor: Account) -> None:
    brand = await _search(doctor, "Dolo 650")
    assert brand[0]["brand_name"] == "Dolo 650" and brand[0]["matched_on"] == "brand"
    assert brand[0]["generic_name"] == "paracetamol" and brand[0]["strength"] == "650 mg"

    synonym = await _search(doctor, "acetaminophen")
    assert synonym and all(
        h["generic_name"] == "paracetamol" for h in synonym if h["matched_on"] == "synonym"
    )
    assert synonym[0]["matched_on"] == "synonym"

    generic = await _search(doctor, "amoxicillin")
    assert {h["strength"] for h in generic if h["matched_on"] == "generic"} >= {"250 mg", "500 mg"}
    assert all(h["unverified_source"] for h in generic)  # development sample, labelled as such


async def test_typo_is_only_a_fuzzy_candidate(doctor: Account) -> None:
    hits = await _search(doctor, "paracetmol")
    assert hits and hits[0]["generic_name"] == "paracetamol"
    assert hits[0]["matched_on"] == "fuzzy"  # never presented as an exact match


async def test_match_policy(doctor: Account) -> None:
    import uuid

    from app.core.db import get_sessionmaker, set_tenant
    from app.modules.medicines import service

    org_id = uuid.UUID(doctor.user["organization"]["id"])
    async with get_sessionmaker()() as session:
        await set_tenant(session, org_id)
        assert (await service.match(session, org_id, "Dolo 650")).kind == "exact"
        assert (await service.match(session, org_id, "frusemide")).kind == "synonym"
        fuzzy = await service.match(session, org_id, "metformine")
        assert fuzzy.kind == "fuzzy" and fuzzy.candidates[0].generic_name == "metformin"
        assert (await service.match(session, org_id, "zzqx unknown drug")).kind == "none"


async def test_org_local_entry_is_private_to_its_organization(
    doctor: Account, other_org_doctor: Account
) -> None:
    r = await doctor.client.post(
        API,
        headers=doctor.headers,
        json={"generic_name": "Hospiderm", "strength": "1%", "dosage_form": "cream", "route": "topical"},
    )
    assert r.status_code == 201, r.text
    assert r.json()["is_org_local"] is True and r.json()["unverified_source"] is False
    again = await doctor.client.post(
        API,
        headers=doctor.headers,
        json={"generic_name": "hospiderm", "strength": "1%", "dosage_form": "cream", "route": "topical"},
    )
    assert again.status_code == 409

    assert any(h["generic_name"] == "hospiderm" for h in await _search(doctor, "hospiderm"))
    assert not any(h["generic_name"] == "hospiderm" for h in await _search(other_org_doctor, "hospiderm"))
    other = await other_org_doctor.client.get(f"{API}/{r.json()['id']}", headers=other_org_doctor.headers)
    assert other.status_code == 404


async def test_only_admins_add_entries_and_receptionists_cannot_search(doctor: Account) -> None:
    nurse = await invite_and_activate(doctor, ["nurse"])
    r = await nurse.client.post(
        API, headers=nurse.headers, json={"generic_name": "x drug", "dosage_form": "tablet", "route": "oral"}
    )
    assert r.status_code == 403
    receptionist = await invite_and_activate(doctor, ["receptionist"])
    r = await receptionist.client.get(API, headers=receptionist.headers, params={"q": "dolo"})
    assert r.status_code == 403


async def test_app_role_cannot_write_global_rows(doctor: Account, app_conn: Any) -> None:
    org_id = doctor.user["organization"]["id"]
    await app_conn.execute(text("SELECT set_config('app.current_org_id', :o, false)"), {"o": org_id})
    # Reads global rows...
    count = (
        await app_conn.execute(text("SELECT count(*) FROM medicine_catalogue WHERE organization_id IS NULL"))
    ).scalar_one()
    assert count > 0
    # ...but cannot create, change or delete them.
    with pytest.raises(DBAPIError, match="row-level security"):
        await app_conn.execute(
            text(
                "INSERT INTO medicine_catalogue (id, organization_id, generic_name, dosage_form, route, source, "
                "search_text) VALUES (gen_random_uuid(), NULL, 'fake', 'tablet', 'oral', 'x', 'fake')"
            )
        )
    await app_conn.rollback()
    # UPDATE and DELETE policies only cover the tenant's own rows, so global rows are not even targeted.
    # (Regression: a single USING clause also governed DELETE and let a tenant delete global rows.)
    for statement in (
        "UPDATE medicine_catalogue SET is_active = false WHERE organization_id IS NULL",
        "DELETE FROM medicine_catalogue WHERE organization_id IS NULL",
    ):
        await app_conn.execute(text("SELECT set_config('app.current_org_id', :o, false)"), {"o": org_id})
        assert (await app_conn.execute(text(statement))).rowcount == 0, statement
        await app_conn.rollback()
    await app_conn.execute(text("SELECT set_config('app.current_org_id', :o, false)"), {"o": org_id})
    after = (
        await app_conn.execute(
            text("SELECT count(*) FROM medicine_catalogue WHERE organization_id IS NULL AND is_active")
        )
    ).scalar_one()
    assert after == count
