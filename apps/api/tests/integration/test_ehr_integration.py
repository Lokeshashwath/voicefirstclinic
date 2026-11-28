"""Phase 5: EHR integration, end to end against in-process fakes (FHIR R4 and a hospital REST API).

Workflow E: connect, discover, search, stage, review and import a patient, sync approved documents.
Workflow F: the EHR is down, clinical work continues, the job retries and succeeds exactly once.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.integrations import worker
from app.integrations.contexts import TRANSPORT_OVERRIDE
from tests.conftest import Account
from tests.fakes.fhir_server import FhirState, build_fhir_app, seed_patient
from tests.fakes.hospital_api import ENDPOINTS, MAPPINGS, HospitalState, build_hospital_app, seed
from tests.integration.test_history import _signed_rx
from tests.integration.test_prescriptions import _patient, _ready_to_sign

INT = "/api/v1/integrations"
AUTO = {
    "clinical_note": "auto_on_approval",
    "prescription": "auto_on_approval",
    "discharge_summary": "auto_on_approval",
}


@pytest.fixture(autouse=True)
def _clear_overrides() -> Iterator[None]:
    yield
    TRANSPORT_OVERRIDE.clear()


async def _mode(acct: Account, mode: str) -> None:
    r = await acct.client.put(
        "/api/v1/organizations/current", headers=acct.headers, json={"operating_mode": mode}
    )
    assert r.status_code == 200, r.text


async def _connect(acct: Account, app: Any, **body: Any) -> dict[str, Any]:
    payload = {
        "name": "City Hospital FHIR",
        "connector_type": "fhir_r4",
        "base_url": "http://fhir.test",
        "auth_type": "none",
        "sync_policy": AUTO,
        **body,
    }
    r = await acct.client.post(f"{INT}/connections", headers=acct.headers, json=payload)
    assert r.status_code == 201, r.text
    conn = r.json()
    TRANSPORT_OVERRIDE[uuid.UUID(conn["id"])] = httpx.ASGITransport(app=app)
    return conn


async def _test(acct: Account, conn_id: str) -> dict[str, Any]:
    r = await acct.client.post(f"{INT}/connections/{conn_id}/test", headers=acct.headers)
    assert r.status_code == 200, r.text
    return r.json()


async def _jobs(acct: Account, **params: str) -> list[dict[str, Any]]:
    r = await acct.client.get(f"{INT}/jobs", headers=acct.headers, params=params)
    assert r.status_code == 200, r.text
    return list(r.json())


async def owner_exec(sql: str, **params: Any) -> None:
    """Test-only state changes that bypass the API (as the table owner)."""
    engine = create_async_engine(os.environ["DATABASE_OWNER_URL"])
    async with engine.begin() as c:
        await c.execute(text(sql), params)
    await engine.dispose()


async def _make_due() -> None:
    """Skip the backoff wait (the outage drill would otherwise wait a minute)."""
    await owner_exec(
        "UPDATE synchronization_jobs SET next_attempt_at = now() WHERE status = 'failed_retryable'"
    )


async def _link_directly(conn_id: str, patient_id: str, external_id: str) -> None:
    """Link a local patient to an EHR id, as the staged-patient review would."""
    from app.core.crypto import encrypt_str
    from app.integrations.staging import _ident_hash

    await owner_exec(
        "INSERT INTO patient_identifiers (id, organization_id, patient_id, system, value_enc, value_hash, is_primary,"
        " created_at, updated_at) SELECT :id, organization_id, id, :system, :enc, :hash, false, now(), now()"
        " FROM patients WHERE id = :pid",
        id=uuid.uuid4(),
        system=f"ehr:{conn_id}",
        enc=encrypt_str(external_id),
        hash=_ident_hash(uuid.UUID(conn_id), external_id),
        pid=uuid.UUID(patient_id),
    )


async def _import_patient(acct: Account, conn_id: str, family: str = "Synthetic") -> str:
    r = await acct.client.post(
        f"{INT}/connections/{conn_id}/patients/search", headers=acct.headers, json={"family_name": family}
    )
    assert r.status_code == 200, r.text
    found = r.json()
    assert len(found) == 1 and found[0]["linked_patient_id"] is None
    r = await acct.client.post(
        f"{INT}/connections/{conn_id}/patients/stage",
        headers=acct.headers,
        json={"external_patient_id": found[0]["external_id"]},
    )
    assert r.status_code == 201, r.text
    staged = r.json()
    facts = [rec["id"] for rec in staged["records"]]
    r = await acct.client.post(
        f"{INT}/staged/{staged['patient_record']['id']}/link",
        headers=acct.headers,
        json={"action": "create", "import_record_ids": facts, "confirm_not_duplicate": True},
    )
    assert r.status_code == 200, r.text
    return str(r.json()["patient_id"])


@pytest.fixture
def fhir() -> FhirState:
    state = FhirState()
    seed_patient(state)
    return state


async def test_workflow_e_connect_import_and_sync(doctor: Account, fhir: FhirState) -> None:
    await _mode(doctor, "integrated")
    conn = await _connect(doctor, build_fhir_app(fhir))
    assert conn["status"] == "draft"
    tested = await _test(doctor, conn["id"])
    assert tested["result"]["ok"] is True and tested["result"]["version"] == "4.0.1"
    caps = tested["capabilities"]
    assert caps["document_bundle"] and caps["inbound_patients"] and "Patient" in caps["conditional_create"]
    assert tested["connection"]["status"] == "active"

    # Search and stage: data waits for review; the malformed Condition is rejected and counted
    r = await doctor.client.post(
        f"{INT}/connections/{conn['id']}/patients/search",
        headers=doctor.headers,
        json={"family_name": "Synth"},
    )
    ext = r.json()[0]["external_id"]
    r = await doctor.client.post(
        f"{INT}/connections/{conn['id']}/patients/stage",
        headers=doctor.headers,
        json={"external_patient_id": ext},
    )
    staged = r.json()
    assert staged["rejected"] == 1
    kinds = sorted(rec["resource_type"] for rec in staged["records"])
    assert kinds == ["allergy", "condition", "medication"]
    assert all(
        rec["status"] == "staged" and rec["payload"]["source"] == f"ehr:{conn['id']}"
        for rec in staged["records"]
    )
    queue = (await doctor.client.get(f"{INT}/staged", headers=doctor.headers)).json()
    assert [q["id"] for q in queue] == [staged["patient_record"]["id"]]

    # Import only the allergy: nothing else enters the record
    allergy = next(rec["id"] for rec in staged["records"] if rec["resource_type"] == "allergy")
    r = await doctor.client.post(
        f"{INT}/staged/{staged['patient_record']['id']}/link",
        headers=doctor.headers,
        json={"action": "create", "import_record_ids": [allergy], "confirm_not_duplicate": True},
    )
    assert r.status_code == 200, r.text
    patient_id = r.json()["patient_id"]
    assert r.json()["imported"] == 1
    allergies = (
        await doctor.client.get(f"/api/v1/patients/{patient_id}/allergies", headers=doctor.headers)
    ).json()
    assert [a["substance_text"] for a in allergies] == ["Penicillin"] and allergies[0]["source"] == "ehr"
    conditions = (
        await doctor.client.get(f"/api/v1/patients/{patient_id}/conditions", headers=doctor.headers)
    ).json()
    assert conditions == []
    r = await doctor.client.post(
        f"{INT}/connections/{conn['id']}/patients/search",
        headers=doctor.headers,
        json={"family_name": "Synth"},
    )
    assert r.json()[0]["linked_patient_id"] == patient_id

    # Approve a prescription: the job is written in the approval transaction, then delivered
    await _ready_to_sign(doctor)
    await _signed_rx(doctor, patient_id)
    jobs = await _jobs(doctor)
    assert (
        len(jobs) == 1 and jobs[0]["status"] == "pending" and jobs[0]["local_resource_type"] == "prescription"
    )
    counts = await worker.run_once()
    assert counts == {"succeeded": 1}
    job = (await _jobs(doctor))[0]
    assert job["status"] == "succeeded" and job["external_id"].startswith("Bundle/")
    bundles = fhir.all("Bundle")
    assert len(bundles) == 1 and bundles[0]["type"] == "document"
    composition = bundles[0]["entry"][0]["resource"]
    assert composition["subject"]["reference"] == f"Patient/{ext}" and composition["status"] == "final"
    meds = fhir.all("MedicationRequest")
    assert len(meds) == 1 and meds[0]["medicationCodeableConcept"]["text"].lower().startswith(
        "paracetamol 650 mg"
    )
    assert meds[0]["dispenseRequest"]["expectedSupplyDuration"]["value"] == 3

    status = (
        await doctor.client.get(
            f"{INT}/sync-status",
            headers=doctor.headers,
            params={"resource_type": "prescription", "resource_id": job["local_resource_id"]},
        )
    ).json()
    assert status["integrated"] is True and status["jobs"][0]["status"] == "succeeded"
    detail = (await doctor.client.get(f"{INT}/jobs/{job['id']}", headers=doctor.headers)).json()
    assert (
        detail["logs"][0]["outcome"] == "succeeded" and detail["logs"][0]["request_summary"]["requests"] == 2
    )


async def test_workflow_f_outage_then_exactly_once(doctor: Account, fhir: FhirState) -> None:
    await _mode(doctor, "hybrid")
    conn = await _connect(doctor, build_fhir_app(fhir), settings={"document_format": "document_reference"})
    await _test(doctor, conn["id"])
    patient_id = await _import_patient(doctor, conn["id"])
    await _ready_to_sign(doctor)

    fhir.down = True  # the EHR goes away
    await _signed_rx(doctor, patient_id)  # clinical work is unaffected
    assert (await worker.run_once()) == {"failed_retryable": 1}
    job = (await _jobs(doctor))[0]
    assert job["status"] == "failed_retryable" and job["last_error_code"] == "transient"
    assert (
        job["attempt_count"] == 1
        and job["next_attempt_at"] is not None
        and "retried automatically" in job["action_hint"]
    )
    assert (await worker.run_once()) == {}  # not due yet: backoff
    other = (await _patient(doctor))["id"]
    await _signed_rx(doctor, other)  # still working; unlinked patient
    summary = (await doctor.client.get(f"{INT}/summary", headers=doctor.headers)).json()
    assert summary["queued"] == 2 and summary["failed"] == 1

    fhir.down = False  # back up
    await _make_due()
    counts = await worker.run_once()
    assert counts == {"succeeded": 1, "failed_permanent": 1}  # the unlinked patient needs action
    jobs = {j["local_resource_id"]: j for j in await _jobs(doctor)}
    done = [j for j in jobs.values() if j["status"] == "succeeded"]
    assert len(done) == 1 and done[0]["external_id"].startswith("DocumentReference/")
    failed = [j for j in jobs.values() if j["status"] == "failed_permanent"]
    assert failed[0]["last_error_code"] == "validation" and "not linked" in failed[0]["last_error_message"]
    assert failed[0]["action_hint"]
    assert (
        len(fhir.all("DocumentReference")) == 1
        and fhir.all("DocumentReference")[0]["content"][0]["attachment"]["contentType"] == "application/pdf"
    )
    creates = fhir.creates

    # Exactly once: replays never create a second remote document
    assert (await worker.run_once()) == {}
    rx_id = done[0]["local_resource_id"]
    rx = (await doctor.client.get(f"/api/v1/prescriptions/{rx_id}", headers=doctor.headers)).json()
    r = await doctor.client.post(
        f"/api/v1/prescriptions/{rx_id}/approve",
        headers={**doctor.headers, "If-Match": f'"{rx["current_version"]}"'},
    )
    assert r.status_code == 200  # duplicate approval is an idempotent replay
    r = await doctor.client.post(
        f"{INT}/connections/{conn['id']}/sync",
        headers=doctor.headers,
        json={"resource_type": "prescription", "resource_id": rx_id},
    )
    assert r.status_code == 202 and r.json()["id"] == done[0]["id"]  # same idempotency key, same job
    assert len(await _jobs(doctor)) == 2
    # simulate a worker crash after the EHR accepted, before we recorded it
    await owner_exec(
        "UPDATE synchronization_jobs SET status='pending', external_id=NULL WHERE id=:i",
        i=uuid.UUID(done[0]["id"]),
    )
    assert (await worker.run_once()) == {"succeeded": 1}
    assert fhir.creates == creates  # conditional create found the existing DocumentReference
    assert len(fhir.all("DocumentReference")) == 1


async def test_auth_failure_pauses_connection_until_fixed(doctor: Account, fhir: FhirState) -> None:
    await _mode(doctor, "integrated")
    fhir.require_token = "token-A"
    conn = await _connect(doctor, build_fhir_app(fhir), auth_type="bearer", credentials={"token": "token-A"})
    await _test(doctor, conn["id"])
    patient_id = await _import_patient(doctor, conn["id"])
    await _ready_to_sign(doctor)
    fhir.require_token = "token-B"  # the hospital rotates the key
    await _signed_rx(doctor, patient_id)
    assert (await worker.run_once()) == {"failed_retryable": 1}
    job = (await _jobs(doctor))[0]
    assert job["last_error_code"] == "auth" and job["attempt_count"] == 0  # not counted against the job
    c = (await doctor.client.get(f"{INT}/connections/{conn['id']}", headers=doctor.headers)).json()
    assert c["status"] == "error" and "credentials" in c["status_reason"]
    await _make_due()
    assert (await worker.run_once()) == {}  # an errored connection's jobs wait

    r = await doctor.client.patch(
        f"{INT}/connections/{conn['id']}", headers=doctor.headers, json={"credentials": {"token": "token-B"}}
    )
    assert r.status_code == 200
    assert (await _test(doctor, conn["id"]))["connection"]["status"] == "active"
    await _make_due()
    assert (await worker.run_once()) == {"succeeded": 1}


async def test_standalone_mode_never_queues(doctor: Account) -> None:
    r = await doctor.client.post(
        f"{INT}/connections",
        headers=doctor.headers,
        json={"name": "Test EHR", "connector_type": "fhir_r4", "base_url": "http://fhir.test"},
    )
    assert r.status_code == 409 and "standalone" in r.json()["detail"]
    await _ready_to_sign(doctor)
    await _signed_rx(doctor, (await _patient(doctor))["id"])
    assert await _jobs(doctor) == []
    assert (await doctor.client.get(f"{INT}/summary", headers=doctor.headers)).json()["integrated"] is False


async def test_manual_sync_only_for_approved_documents(doctor: Account, fhir: FhirState) -> None:
    await _mode(doctor, "integrated")
    conn = await _connect(doctor, build_fhir_app(fhir), sync_policy={})
    await _test(doctor, conn["id"])
    patient = await _patient(doctor)
    rx = (
        await doctor.client.post(
            "/api/v1/prescriptions", headers=doctor.headers, json={"patient_id": patient["id"]}
        )
    ).json()
    r = await doctor.client.post(
        f"{INT}/connections/{conn['id']}/sync",
        headers=doctor.headers,
        json={"resource_type": "prescription", "resource_id": rx["id"]},
    )
    assert r.status_code == 400 and "approved" in r.json()["detail"]
    await _ready_to_sign(doctor)
    await _signed_rx(doctor, patient["id"])
    assert await _jobs(doctor) == []  # manual policy: nothing queued on approval


async def test_credentials_are_never_returned_or_logged(
    doctor: Account, fhir: FhirState, owner_conn: Any
) -> None:
    await _mode(doctor, "integrated")
    secret = "s3cret-bearer-token-value-123"
    fhir.require_token = secret
    conn = await _connect(doctor, build_fhir_app(fhir), auth_type="bearer", credentials={"token": secret})
    await _test(doctor, conn["id"])
    for path in (f"{INT}/connections", f"{INT}/connections/{conn['id']}"):
        body = (await doctor.client.get(path, headers=doctor.headers)).text
        assert secret not in body and '"has_credentials":true' in body
    raw = (
        await owner_conn.execute(
            text("SELECT credentials_enc FROM ehr_connections WHERE id = :i"), {"i": conn["id"]}
        )
    ).scalar_one()
    assert secret.encode() not in bytes(raw)  # encrypted at rest
    audit = (
        (
            await owner_conn.execute(
                text("SELECT metadata::text FROM audit_logs WHERE resource_id = :i"), {"i": conn["id"]}
            )
        )
        .scalars()
        .all()
    )
    assert audit and all(secret not in m for m in audit)


async def test_other_organizations_cannot_see_connections_or_jobs(
    doctor: Account, other_org_doctor: Account, fhir: FhirState
) -> None:
    await _mode(doctor, "integrated")
    conn = await _connect(doctor, build_fhir_app(fhir))
    await _test(doctor, conn["id"])
    r = await other_org_doctor.client.get(f"{INT}/connections/{conn['id']}", headers=other_org_doctor.headers)
    assert r.status_code == 404
    assert (
        await other_org_doctor.client.get(f"{INT}/connections", headers=other_org_doctor.headers)
    ).json() == []
    assert (await other_org_doctor.client.get(f"{INT}/jobs", headers=other_org_doctor.headers)).json() == []


async def test_non_r4_server_is_refused(doctor: Account) -> None:
    from fastapi import FastAPI

    stu3 = FastAPI()

    @stu3.get("/metadata")
    async def meta() -> dict[str, Any]:
        return {"resourceType": "CapabilityStatement", "fhirVersion": "3.0.2", "rest": []}

    await _mode(doctor, "integrated")
    conn = await _connect(doctor, stu3)
    out = await _test(doctor, conn["id"])
    assert out["result"]["ok"] is False and "not R4" in out["result"]["message"]
    assert out["connection"]["status"] == "draft"


# --- REST connector --------------------------------------------------------------------------------


async def test_rest_connector_with_declarative_mappings(doctor: Account) -> None:
    hospital = HospitalState(api_key="hk-test")
    seed(hospital)
    await _mode(doctor, "integrated")
    conn = await _connect(
        doctor,
        build_hospital_app(hospital),
        name="Mock Hospital",
        connector_type="rest",
        base_url="http://hospital.test",
        auth_type="bearer",
        credentials={"token": "hk-test"},
        settings={"endpoints": ENDPOINTS},
    )
    r = await doctor.client.put(
        f"{INT}/connections/{conn['id']}/mappings", headers=doctor.headers, json={"mappings": MAPPINGS}
    )
    assert r.status_code == 200 and len(r.json()) == len(MAPPINGS)
    dry = await doctor.client.post(
        f"{INT}/connections/{conn['id']}/mappings/dry-run",
        headers=doctor.headers,
        json={"resource_type": "patient", "direction": "inbound", "sample": hospital.patients["P-77"]},
    )
    assert dry.json() == {
        "ok": True,
        "output": {
            "external_id": "P-77",
            "given_name": "Arun",
            "family_name": "Synthetic",
            "birth_date": "1979-06-12",
            "gender": "male",
        },
        "errors": [],
    }
    bad = await doctor.client.post(
        f"{INT}/connections/{conn['id']}/mappings/dry-run",
        headers=doctor.headers,
        json={
            "resource_type": "patient",
            "direction": "inbound",
            "sample": {"full_name": "X", "dob": "1979-06-12"},
        },
    )
    assert bad.json()["ok"] is False and any("patient_no" in e for e in bad.json()["errors"])

    tested = await _test(doctor, conn["id"])
    assert (
        tested["result"]["ok"]
        and tested["capabilities"]["inbound_patients"]
        and tested["capabilities"]["outbound_documents"]
    )
    patient_id = await _import_patient(doctor, conn["id"], family="Arun")
    allergies = (
        await doctor.client.get(f"/api/v1/patients/{patient_id}/allergies", headers=doctor.headers)
    ).json()
    assert [(a["substance_text"], a["severity"]) for a in allergies] == [
        ("Sulfonamides", "severe")
    ]  # malformed one rejected

    await _ready_to_sign(doctor)
    await _signed_rx(doctor, patient_id)
    assert (await worker.run_once()) == {"succeeded": 1}
    assert len(hospital.documents) == 1
    doc = next(iter(hospital.documents.values()))
    assert (
        doc["patient_no"] == "P-77" and doc["category"] == "RX" and doc["doctor"]["reg_no"] == "KMC-SYN-12345"
    )
    job = (await _jobs(doctor))[0]
    await owner_exec("UPDATE synchronization_jobs SET status='pending' WHERE id=:i", i=uuid.UUID(job["id"]))
    assert (await worker.run_once()) == {"succeeded": 1}
    assert len(hospital.documents) == 1  # Idempotency-Key replay returned the original document


async def test_mapping_rejects_unknown_transforms(doctor: Account) -> None:
    await _mode(doctor, "integrated")
    conn = await _connect(
        doctor,
        build_hospital_app(HospitalState()),
        connector_type="rest",
        base_url="http://hospital.test",
        settings={"endpoints": ENDPOINTS},
    )
    r = await doctor.client.put(
        f"{INT}/connections/{conn['id']}/mappings",
        headers=doctor.headers,
        json={
            "mappings": [
                {
                    "resource_type": "patient",
                    "direction": "inbound",
                    "canonical_path": "given_name",
                    "external_path": "x",
                    "transform": "__import__('os').system",
                }
            ]
        },
    )
    assert r.status_code == 400 and "Unknown transform" in r.json()["detail"]
    r = await doctor.client.post(
        f"{INT}/connections",
        headers=doctor.headers,
        json={
            "name": "Bad",
            "connector_type": "rest",
            "base_url": "http://h.test",
            "settings": {"endpoints": {"test": {"method": "GET", "path": "http://evil.test/x"}}},
        },
    )
    assert r.status_code == 400


# --- SMART App Launch --------------------------------------------------------------------------------


async def _launch(acct: Account, fhir: FhirState, *, launch: str | None) -> dict[str, Any]:
    from urllib.parse import parse_qs, urlparse

    r = await acct.client.post(
        f"{INT}/smart/authorize", headers=acct.headers, json={"iss": "http://fhir.test/", "launch": launch}
    )
    assert r.status_code == 200, r.text
    url = urlparse(r.json()["authorize_url"])
    q = {k: v[0] for k, v in parse_qs(url.query).items()}
    assert (
        q["code_challenge_method"] == "S256"
        and q["aud"] == "http://fhir.test"
        and q["client_id"] == "copilot-test"
    )
    assert ("launch" in q) == (launch is not None)
    # The browser would now visit the EHR's authorize endpoint; do that against the fake.
    transport = TRANSPORT_OVERRIDE[uuid.UUID(r.json()["connection_id"])]
    async with httpx.AsyncClient(transport=transport, base_url="http://fhir.test") as ehr:
        redirect = await ehr.get(f"{url.path}?{url.query}")
    assert redirect.status_code == 302
    back = {k: v[0] for k, v in parse_qs(urlparse(redirect.headers["location"]).query).items()}
    assert back["state"] == q["state"]
    r = await acct.client.post(
        f"{INT}/smart/callback", headers=acct.headers, json={"code": back["code"], "state": back["state"]}
    )
    assert r.status_code == 200, r.text
    return dict(r.json())


async def test_smart_app_launch_with_pkce(
    doctor: Account, fhir: FhirState, other_org_doctor: Account
) -> None:
    await _mode(doctor, "integrated")
    pid = next(iter(fhir.resources["Patient"]))
    fhir.launches["launch-abc"] = pid
    conn = await _connect(
        doctor,
        build_fhir_app(fhir),
        name="EHR launch",
        auth_type="smart_app_launch",
        credentials={"client_id": "copilot-test", "redirect_uri": "http://localhost:3010/smart/callback"},
    )
    tested = await _test(doctor, conn["id"])
    assert tested["result"]["ok"] and "SMART" in tested["result"]["message"]
    assert tested["capabilities"]["outbound_documents"] is False  # launch-only: never syncs in the background

    # Unlinked patient: staged for review, never auto-linked
    ctx = await _launch(doctor, fhir, launch="launch-abc")
    assert ctx["external_patient_id"] == pid and ctx["patient_id"] is None and ctx["staged_record_id"]
    review = (
        await doctor.client.get(f"{INT}/staged/{ctx['staged_record_id']}", headers=doctor.headers)
    ).json()
    assert review["patient_record"]["payload"]["given_name"] == "Meera"
    r = await doctor.client.post(
        f"{INT}/staged/{ctx['staged_record_id']}/link",
        headers=doctor.headers,
        json={"action": "create", "confirm_not_duplicate": True},
    )
    local = r.json()["patient_id"]

    # Linked now: the next launch resolves to the local patient (standalone launch picks the default patient)
    ctx = await _launch(doctor, fhir, launch=None)
    assert ctx["patient_id"] == local and ctx["staged_record_id"] is None

    # The state is single use and bound to the user who started it
    r = await doctor.client.post(
        f"{INT}/smart/authorize", headers=doctor.headers, json={"iss": "http://fhir.test"}
    )
    state = dict(x.split("=", 1) for x in r.json()["authorize_url"].split("?", 1)[1].split("&"))["state"]
    r = await other_org_doctor.client.post(
        f"{INT}/smart/callback", headers=other_org_doctor.headers, json={"code": "x", "state": state}
    )
    assert r.status_code == 400
    r = await doctor.client.post(
        f"{INT}/smart/callback", headers=doctor.headers, json={"code": "x", "state": state}
    )
    assert r.status_code == 400 and "expired or was already used" in r.json()["detail"]

    # An iss that is not a configured connection is refused (no redirects to arbitrary servers)
    r = await doctor.client.post(
        f"{INT}/smart/authorize", headers=doctor.headers, json={"iss": "https://evil.example/fhir"}
    )
    assert r.status_code == 404
