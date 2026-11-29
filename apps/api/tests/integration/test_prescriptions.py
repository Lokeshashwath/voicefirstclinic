"""Workflow C: dictate → structured items → clarify → verify → sign → PDF. Approval gate in API and DB."""

from __future__ import annotations

import base64
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.conftest import Account, invite_and_activate, synthetic_patient

API = "/api/v1/prescriptions"
# 1x1 transparent PNG: a synthetic "signature".
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
)


async def _patient(acct: Account, **overrides: Any) -> dict[str, Any]:
    r = await acct.client.post(
        "/api/v1/patients",
        headers=acct.headers,
        json=synthetic_patient(date_of_birth="1985-03-14", **overrides),
    )
    assert r.status_code == 201, r.text
    return r.json()


async def _rx(acct: Account, patient_id: str) -> dict[str, Any]:
    r = await acct.client.post(API, headers=acct.headers, json={"patient_id": patient_id})
    assert r.status_code == 201, r.text
    return r.json()


def _if(rx: dict[str, Any]) -> dict[str, str]:
    return {"If-Match": f'"{rx["current_version"]}"'}


async def _dictate(acct: Account, rx: dict[str, Any], words: str) -> dict[str, Any]:
    r = await acct.client.post(
        f"{API}/{rx['id']}/dictation", headers={**acct.headers, **_if(rx)}, json={"text": words}
    )
    assert r.status_code == 200, r.text
    return r.json()


def _codes(item: dict[str, Any]) -> set[str]:
    return {c["code"] for c in item["clarifications"] if c["status"] == "open"}


async def _ready_to_sign(acct: Account) -> None:
    r = await acct.client.put(
        "/api/v1/users/me/doctor-profile", headers=acct.headers, json={"registration_number": "KMC-SYN-12345"}
    )
    assert r.status_code == 200, r.text
    r = await acct.client.put(
        "/api/v1/users/me/signature", headers=acct.headers, files={"file": ("sig.png", PNG, "image/png")}
    )
    assert r.status_code == 200, r.text
    assert r.json()["has_signature"] is True


async def test_spec_example_becomes_a_complete_item(doctor: Account) -> None:
    p = await _patient(doctor)
    rx = await _dictate(
        doctor,
        await _rx(doctor, p["id"]),
        "Prescribe Paracetamol 650 mg, one tablet twice daily after food for three days",
    )
    [item] = rx["content"]["items"]
    assert item["generic_name"] == "paracetamol" and item["strength"] == "650 mg"
    assert item["dosage_form"] == "tablet" and item["route"] == "oral"
    assert (item["dose_value"], item["dose_unit"]) == (1, "tablet")
    assert (item["frequency_code"], item["per_day"]) == ("BD", 2)
    assert (item["duration_value"], item["duration_unit"]) == (3, "days")
    assert item["instructions"] == "after food" and item["quantity"] == 6
    assert _codes(item) == set() and item["item_status"] == "unverified"  # the doctor still verifies
    assert item["medicine_name_text"] == "Paracetamol"  # the doctor's words are preserved
    assert item["catalogue_unverified"] is True  # matched the development sample
    assert item["dose_check"]["status"] == "no_rule"  # never "OK" without a sourced rule
    check = rx["content"]["interaction_check"]
    assert check["status"] == "unavailable" and "no validated" in check["message"].lower()
    assert rx["ai_meta"]["is_mock"] is True and rx["ai_meta"]["prompt_version"] == "rx_parse/v2"


async def test_brand_dictation(doctor: Account) -> None:
    p = await _patient(doctor)
    rx = await _dictate(doctor, await _rx(doctor, p["id"]), "Dolo 650 one tab BD x 3 days after food")
    [item] = rx["content"]["items"]
    assert (item["brand_name"], item["generic_name"], item["strength"]) == (
        "Dolo 650",
        "paracetamol",
        "650 mg",
    )
    assert item["quantity"] == 6 and _codes(item) == set()


@pytest.mark.parametrize(
    ("words", "expected"),
    [
        ("Paracetamol twice daily", {"missing_strength", "missing_dose", "missing_duration"}),
        ("Paracetamol 650 mg one tablet for 3 days", {"missing_frequency"}),
        ("Paracetamol 650, one tablet twice daily for 3 days", {"unit_missing"}),
        ("Paracetmol 650 mg one tablet twice daily for 3 days", {"fuzzy_match"}),
        ("Zorbaxitol 10 mg one tablet once daily for 5 days", {"not_in_catalogue"}),
        ("Paracetamol 600 mg one tablet twice daily for 3 days", {"strength_not_in_catalogue"}),
        ("Hydroxyzine 25 mg one tablet at bedtime for 5 days", {"sound_alike"}),
        ("Cetirizine 10 mg one tablet once daily and twice daily for 5 days", {"conflicting_instructions"}),
        ("Dolo 650 500 mg one tablet BD for 3 days", {"strength_conflict"}),
    ],
)
async def test_ambiguity_raises_clarifications(doctor: Account, words: str, expected: set[str]) -> None:
    p = await _patient(doctor)
    rx = await _dictate(doctor, await _rx(doctor, p["id"]), words)
    [item] = rx["content"]["items"]
    assert expected <= _codes(item), _codes(item)
    assert item["item_status"] == "needs_clarification"
    assert rx["summary"]["can_approve"] is False


async def test_full_workflow_c_with_clarification_edit_verify_sign(doctor: Account, owner_conn: Any) -> None:
    p = await _patient(doctor)
    rx = await _dictate(doctor, await _rx(doctor, p["id"]), "Paracetamol twice daily after food")
    [item] = rx["content"]["items"]
    strength_q = next(c for c in item["clarifications"] if c["code"] == "missing_strength")
    labels = [o["label"] for o in strength_q["options"]]
    assert any("650 mg tablet" in label for label in labels)

    # Approval is impossible with open questions (API)
    blocked = await doctor.client.post(f"{API}/{rx['id']}/approve", headers={**doctor.headers, **_if(rx)})
    assert blocked.status_code == 409 and blocked.json()["code"] == "approval_blocked"
    assert any("question" in b for b in blocked.json()["extra"]["blockers"])

    # ...and in the database, even if the service were bypassed
    with pytest.raises(IntegrityError, match="approve_gate"):
        await owner_conn.execute(
            text("UPDATE prescriptions SET status = 'approved', signed_at = now() WHERE id = :id"),
            {"id": rx["id"]},
        )
    await owner_conn.rollback()

    # Answer the strength question
    choice = next(i for i, label in enumerate(labels) if "650 mg tablet" in label)
    r = await doctor.client.post(
        f"{API}/{rx['id']}/items/{item['id']}/clarifications/{strength_q['id']}/resolve",
        headers={**doctor.headers, **_if(rx)},
        json={"option_index": choice},
    )
    assert r.status_code == 200, r.text
    rx = r.json()
    item = rx["content"]["items"][0]
    assert item["strength"] == "650 mg" and _codes(item) == {"missing_dose", "missing_duration"}

    # Stale version is refused
    stale = await doctor.client.put(
        f"{API}/{rx['id']}", headers={**doctor.headers, "If-Match": '"1"'}, json={"items": []}
    )
    assert stale.status_code == 409

    # The doctor enters the missing dose and duration: the questions close themselves
    r = await doctor.client.put(
        f"{API}/{rx['id']}",
        headers={**doctor.headers, **_if(rx)},
        json={"items": [{"id": item["id"], "dose_value": 1, "dose_unit": "tablet", "duration_value": 5,
                         "duration_unit": "days"}], "follow_up_text": "Review after 5 days"},
    )  # fmt: skip
    assert r.status_code == 200, r.text
    rx = r.json()
    item = rx["content"]["items"][0]
    assert _codes(item) == set() and item["quantity"] == 10 and item["item_status"] == "unverified"

    # Verify, then the doctor still needs a registration number and signature
    r = await doctor.client.post(
        f"{API}/{rx['id']}/items/{item['id']}/verify", headers={**doctor.headers, **_if(rx)}
    )
    assert r.status_code == 200
    rx = r.json()
    assert any("signature" in b for b in rx["summary"]["blockers"])
    await _ready_to_sign(doctor)

    r = await doctor.client.post(f"{API}/{rx['id']}/approve", headers={**doctor.headers, **_if(rx)})
    assert r.status_code == 200, r.text
    approved = r.json()
    assert approved["status"] == "approved" and approved["signed_at"] and approved["pdf_document_id"]
    again = await doctor.client.post(f"{API}/{rx['id']}/approve", headers=doctor.headers)
    assert again.status_code == 200  # idempotent

    pdf = await doctor.client.get(f"{API}/{rx['id']}/pdf", headers=doctor.headers)
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")

    meds = (await doctor.client.get(f"/api/v1/patients/{p['id']}/medications", headers=doctor.headers)).json()
    assert any(m["name_text"].startswith("paracetamol 650 mg") and m["source"] == "prescribed" for m in meds)

    versions = (await doctor.client.get(f"{API}/{rx['id']}/versions", headers=doctor.headers)).json()
    assert [v["change_origin"] for v in versions][-1] == "approval"

    edit = await doctor.client.put(
        f"{API}/{rx['id']}", headers={**doctor.headers, **_if(approved)}, json={"items": []}
    )
    assert edit.status_code == 409  # approved is immutable; amend instead
    amended = await doctor.client.post(f"{API}/{rx['id']}/amend", headers=doctor.headers)
    assert amended.status_code == 201
    assert all(i["item_status"] != "verified" for i in amended.json()["content"]["items"])


async def test_allergy_is_a_hard_warning_that_needs_a_reason(doctor: Account) -> None:
    p = await _patient(doctor)
    r = await doctor.client.post(
        f"/api/v1/patients/{p['id']}/allergies",
        headers=doctor.headers,
        json={"substance_text": "Penicillin", "severity": "severe", "reaction": "Hives"},
    )
    assert r.status_code == 201
    rx = await _dictate(doctor, await _rx(doctor, p["id"]), "Amoxicillin 500 mg one capsule TDS for 5 days")
    item = rx["content"]["items"][0]
    [warning] = [w for w in item["warnings"] if w["code"] == "allergy"]
    assert warning["severity"] == "hard" and "penicillin" in warning["message"].lower()
    assert rx["summary"]["unacknowledged_hard_warnings"] == 1

    short = await doctor.client.post(
        f"{API}/{rx['id']}/items/{item['id']}/warnings/{warning['id']}/acknowledge",
        headers={**doctor.headers, **_if(rx)},
        json={"reason": "ok"},
    )
    assert short.status_code == 422  # a reason is required
    r = await doctor.client.post(
        f"{API}/{rx['id']}/items/{item['id']}/warnings/{warning['id']}/acknowledge",
        headers={**doctor.headers, **_if(rx)},
        json={"reason": "Allergy history unconfirmed; tolerated amoxicillin in 2024 (synthetic)."},
    )
    assert r.status_code == 200
    w = r.json()["content"]["items"][0]["warnings"][0]
    assert w["acknowledged"] is True and w["override_reason"].startswith("Allergy history")


async def test_sourced_dose_rule_flags_an_excessive_daily_dose(doctor: Account, owner_conn: Any) -> None:
    await owner_conn.execute(
        text(
            "INSERT INTO dose_rules (id, generic_name, age_min_years, max_single_dose_mg, max_daily_dose_mg, "
            "source_citation) VALUES (gen_random_uuid(), 'paracetamol', 18, 1000, 4000, "
            "'TEST FIXTURE ONLY - not a clinical source')"
        )
    )
    await owner_conn.commit()
    try:
        p = await _patient(doctor)
        rx = await _dictate(
            doctor, await _rx(doctor, p["id"]), "Paracetamol 650 mg two tablets QID for 3 days"
        )
        item = rx["content"]["items"][0]
        assert item["dose_check"]["status"] == "exceeds"
        assert {w["code"] for w in item["warnings"]} == {"dose_exceeds_single", "dose_exceeds_daily"}
        assert item["dose_check"]["source"].startswith("TEST FIXTURE")
    finally:
        await owner_conn.execute(text("DELETE FROM dose_rules WHERE source_citation LIKE 'TEST FIXTURE%'"))
        await owner_conn.commit()


async def test_templates_add_unverified_items(doctor: Account) -> None:
    p = await _patient(doctor)
    rx = await _dictate(doctor, await _rx(doctor, p["id"]), "Dolo 650 one tab BD x 3 days after food")
    r = await doctor.client.post(
        f"{API}/templates",
        headers=doctor.headers,
        json={"name": "Fever (adult)", "prescription_id": rx["id"]},
    )
    assert r.status_code == 201
    template = r.json()
    target = await _rx(doctor, (await _patient(doctor))["id"])
    r = await doctor.client.post(
        f"{API}/{target['id']}/apply-template/{template['id']}", headers={**doctor.headers, **_if(target)}
    )
    assert r.status_code == 200, r.text
    [item] = r.json()["content"]["items"]
    assert item["provenance"] == "template" and item["item_status"] == "unverified"


async def test_prescriptions_are_tenant_and_role_isolated(doctor: Account, other_org_doctor: Account) -> None:
    p = await _patient(doctor)
    rx = await _rx(doctor, p["id"])
    assert (
        await other_org_doctor.client.get(f"{API}/{rx['id']}", headers=other_org_doctor.headers)
    ).status_code == 404
    receptionist = await invite_and_activate(doctor, ["receptionist"])
    r = await receptionist.client.post(API, headers=receptionist.headers, json={"patient_id": p["id"]})
    assert r.status_code == 403
